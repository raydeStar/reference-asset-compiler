"""The game review road: a finished character GLB to a playable, closeup-checked review in the game.

A recipe names the character, its source GLB and which material slots are skin and hair; everything the first
character (Remora, 2026-11-07) taught is a default here rather than something to rediscover:

- Rest morph weights are baked into the basis (Unreal rests every morph at 0).
- The hands are fitted to the mesh (the landmark route drops Manny's hand in by forearm direction alone).
- The body is heat-weighted on a watertight voxel stand-in (the rig's own bind fell back to envelope capsules).
- The landmark rig is given Manny's bone axes, or every Manny clip rolls the forearms and knees.
- The head is rigid (face, hair, eyes, mouth) and the skin blends head -> neck_02 -> neck_01 below the chin: the
  envelope weights hung the chin on the spine and it stepped whenever the idle tilted the head.
- Skin gets no subsurface scatter in a band under the hair (vertex colour mask): with Substrate and virtual shadow
  maps the hair's shadow edge scattered into a red glow along the hairline.
- glTF normal maps are flipped to Unreal's convention; hair gets Unreal's hair shading along a flow map baked
  from the mesh (default-lit hair read plastic, and at Unreal's specular 0.5 wet).
- Skin is less saturated and slightly darker than the paint, so it does not read flat orange in warm light.
- Faces are judged in the game's own light, in fixed front, three-quarter and low views, plus four body views.

``resolve`` turns a recipe into the job every step reads (absolute paths, every default filled in), so a receipt
shows exactly what ran. Nothing here runs Blender or Unreal; run_game_review.ps1 does.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

RECIPE_SCHEMA = "reference-asset-compiler.game-review-recipe.v1"
DRAWN_POINTS_SCHEMA = "reference-asset-compiler.drawn-character-points.v1"
JOB_SCHEMA = "reference-asset-compiler.game-review-job.v1"

RIGID_HEAD_MATERIALS = ("hair", "scalp", "eyes", "Eye_Lashes", "Eye_Occlusion", "teeth", "tongue",
                        "Mouth_Interior")
"""Substrings of material names that ride the head bone alone. Expressions are morph targets, so nothing is lost."""

HEAD_WEIGHTS = {
    # Heights below the measured chin (metres, for a ~1.7 m character; scaled by measured height / 1.7).
    # Remora: chin 1.500 -> head 1.495, neck_02 1.465, neck_01 1.430, untouched below 1.410.
    "head_below_chin_m": 0.005,
    "neck_02_below_chin_m": 0.035,
    "neck_01_below_chin_m": 0.070,
    "keep_below_chin_m": 0.090,
}

SKIN_LOOK = {"subsurface": True, "saturation": 0.82, "albedo": 0.92, "specular": 0.35, "scatter": 1.0,
             "scatter_mask": True}
HAIR_LOOK = {"shading": "hair", "roughness": 0.55, "specular": 0.3, "scatter": 0.5}
"""Unreal's hair shading along a flow map baked from the mesh. Mark picked it on Remora (2026-11-07) over the
default-lit roughness 0.55 / specular 0.2, which read plastic; `"shading": "default"` in a look restores that."""
BIND = {"method": "voxel_heat", "voxel_m": 0.006, "hole_cap_ratio": 0.5, "hip_release_cm": 20.0,
        "hip_release_take": 0.75, "layer_follow_mm": 20.0, "armhole_hold_cm": 4.0, "limb_enclosure_cm": 15.0,
        "waist_hold_cm": 6.0}
"""The landmark rig's own heat bind fails on a layered character and falls back to envelope capsules (Remora's
arms split four ways, trousers and tunic flung out in every stride). voxel_heat rebinds on a watertight stand-in.
The stand-in's heat then gives the buttock to the thigh and gives outfit layers a few millimetres apart slightly
different weights: hip_release and layer_follow correct both (Mark passed them on Remora V22, 2026-11-09: "that looks
really good"). They belong to voxel_heat; method rig leaves the rig's weights alone. shoulder_release_cm stays opt-in:
it made up for a shoulder joint placed too low, and arm_joints measured_shoulder puts the joint right instead.
armhole_hold_cm keeps the outfit round a bare arm's shoulder with the torso (a sleeved arm is detected and left
alone); Mark passed it on Remora V25 (2026-11-10: "Looks right") and it is a default with the other two.
limb_enclosure_cm keeps a forearm or hand from moving what it only touches in the bind pose: the stand-in welds a hand
resting on a coat into one surface, and Ennix's coat skirt and trousers swung out with his arms (2026-12-19). A
garment keeps a forearm, hand or finger weight only where it wraps that bone (a sleeve within the distance, a cuff
within 6 cm, a glove within 2 cm; a finger only on a garment that also wraps the hand), a weight taken away is not
refilled back, and a hand keeps only its own arm's weights (0 = off).
sleeve_hold_cm, opt-in until reviewed in the game, is the sleeved arm's armhole_hold: the coat's side below the armpit
stays with the torso when the arm lifts (sleeve_hold.py; Ennix 9).
leg_split_cm, opt-in, is for an apron or a skirt front hung across both legs: each half rides its own leg and the two
blend only this near the middle, so the trousers do not come through it in a stride (the Frastown porter 7).
hole_cap_ratio closes the stand-in's holes before the remesh, which keeps only what a surface encloses: Ennix's
hand-and-forearm skin, a tube open at the elbow, was lost, and the skin copied the coat's weights (the forearms went
to strings, 2026-12-19). Seams are welded, and an open loop is capped when its cap is at most this share of its
piece's area (a limb's or sleeve's open end, not a patch's or a cape's outline; 0 = off)."""
_VOXEL_ONLY = ("hole_cap_ratio", "shoulder_release_cm", "hip_release_cm", "hip_release_take", "layer_follow_mm",
               "armhole_hold_cm", "limb_enclosure_cm", "upperarm_reach_cm", "waist_hold_cm", "sleeve_hold_cm",
               "leg_split_cm")
HAIR_MOTION = {"enabled": True, "sway_m": 0.035, "lift_m": 0.025, "free_from_m": 0.01, "free_at_m": 0.09}
"""Sway shapes on the loose hair in front of the ears (still within 1 cm of skin or scalp, free from 9 cm), which
the review's play script drives with a spring from the head's acceleration."""
TEETH_LOOK = {"albedo": 1.6, "roughness": 0.35, "specular": 0.45}
"""The game installer's teeth for Remora (Tools/Characters/Remora.json teeth_albedo_scale; its Teeth material's
roughness and specular). The stock MakeHuman teeth texture at 1x read grey-brown in the game's shadowed mouth (V9)."""
CLOSED_LIDS = {"clear": "auto"}
"""Step 01 repaint of the upper-lid skin a blink uncovers (scripts/blender/clear_closed_lids.py): a head painted from
reference views carries the reference's lashes and liner on the folded lid, which a blink stretches into a dark smear.
Optional settings: stretch, seen_open, lash_band_m (see that module). "auto" (the default since Mark passed Remora's
face, 2026-11-07) repaints when the head has closure morphs and skips with a note when it has not; true requires it."""
MOUTH = {"fit": "auto"}
"""Step 01 mouth fit (scripts/blender/fit_mouth.py): the teeth and tongue moved together so the upper incisor edge sits
just under the lip line measured from the jaw morph, and the tongue given the lower teeth's motion in every morph that
opens the jaw. Optional settings: show_m, tongue_follow, max_shift_m, rest_tolerance. "auto" (the default since Mark
passed Remora's face) fits when the head has teeth and a jaw morph and records why not otherwise; true requires it."""
FACE = {"mouth_morph_gain": {}}
"""The face's lip-sync gains (the game face component's MouthMorphGain, morph name -> gain). The game's viseme table was
tuned on another face, so a face whose jaw needs more travel, or whose parted lips bare the teeth, scales its own mouth
morphs here; empty keeps the table as tuned. The review sets them on the player's face component at runtime and
reports every morph name the mesh does not carry: the game ignores a missing morph, so a misspelt gain does nothing."""
FACE_STATES = ("rest", "idle", "combat", "hurt", "climb", "hang", "glide", "blink")
"""The face pass (-Face): no expression, then each expression the game's face component plays, then the lids shut."""
VISEMES = ("X", "A", "B", "C", "D", "E", "F", "G", "H")
"""Rhubarb's mouth shapes, the game's lip-sync set, each held by the face component itself."""
_LEFT_ALIASES = {
    # MakeHuman name the game's face component drives (left side; the right is mirrored) -> OpenXR controls of a
    # `rac face-rig` head. Sized against Remora's MakeHuman units (face89, peak travel in brackets) and Ennix's
    # converted GNM shapes; the game's own weights then mean what they meant on her.
    "eye-left-closure": {"eyes_closed_l": 1.0},                                   # the blink (10.7 mm)
    "eye-left-slit": {"lid_tightener_l": 1.0, "eyes_closed_l": 0.15},             # narrowed lids (4 mm)
    "eyebrows-left-down": {"brow_lowerer_l": 0.9},                                # (6.8 mm)
    "eyebrows-left-inner-up": {"inner_brow_raiser_l": 1.0},                       # (5.4 mm)
    "eyebrows-left-up": {"inner_brow_raiser_l": 0.5, "outer_brow_raiser_l": 1.0},  # the whole brow (5.3 mm)
    "nose-left-elevation": {"nose_wrinkler_l": 0.8},                              # (5.3 mm)
}
_MOUTH_ALIASES = {
    "mouth-open": {"jaw_drop": 1.0},                                              # the game keeps it under 0.55
    # M B P and combat's pressed lips. No chin raiser: it pouts the lower lip forward, which from the front parts the
    # lips (Ennix K, 2026-12-19: teeth showed at 0.3 and bared at the game's 0.75); a little lip suck presses instead.
    "mouth-compression": {"lip_pressor_l": 1.0, "lip_pressor_r": 1.0, "lip_tightener_l": 0.4,
                          "lip_tightener_r": 0.4, "lip_suck_lb": 0.35, "lip_suck_rb": 0.35},
    "mouth-pursing": {"lip_pucker_l": 1.0, "lip_pucker_r": 1.0},                  # OO W O (17.1 mm)
    "mouth-protusion": {"lip_funneler_lb": 1.0, "lip_funneler_lt": 1.0, "lip_funneler_rb": 1.0,
                        "lip_funneler_rt": 1.0, "lip_pucker_l": 0.3, "lip_pucker_r": 0.3},   # SH CH (17.6 mm)
    "mouth-parling": {"upper_lip_raiser_l": 0.25, "upper_lip_raiser_r": 0.25,
                      "lower_lip_depressor_l": 0.3, "lower_lip_depressor_r": 0.3},   # S T D N, teeth part (3.6 mm)
    "mouth-retraction": {"lip_stretcher_l": 0.8, "lip_stretcher_r": 0.8},         # EE (8.8 mm)
    "mouth-elevation": {"chin_raiser_t": 1.0, "lip_suck_lb": 1.0, "lip_suck_rb": 1.0},   # F V lower lip up (8.3 mm)
    "mouth-depression": {"lip_corner_depressor_l": 1.0, "lip_corner_depressor_r": 1.0,
                         "lower_lip_depressor_l": 0.3, "lower_lip_depressor_r": 0.3},      # corners down (8.9 mm)
    "mouth-depression-retraction": {"lower_lip_depressor_l": 0.8, "lower_lip_depressor_r": 0.8,
                                    "lip_stretcher_l": 0.6, "lip_stretcher_r": 0.6},       # the hurt grimace (11.1 mm)
    "mouth-corner-puller": {"lip_corner_puller_l": 0.65, "lip_corner_puller_r": 0.65},   # smile (13.4 mm)
    "mouth-upward-retraction": {"lip_corner_puller_l": 0.4, "lip_corner_puller_r": 0.4, "lip_stretcher_l": 0.5,
                                "lip_stretcher_r": 0.5, "upper_lip_raiser_l": 0.3,
                                "upper_lip_raiser_r": 0.3},                                # grin (13.2 mm)
}
_INSTALLED_HEAD_ALIASES = {
    # The game's installed hero head (since 2026-12-11) has three controls, and the player's face component drives
    # them: a shared Blink, Speak (the jaw; lip-sync peaks at 0.855 on the wide AA shape, about 30 mm here) and
    # "Ennix signature smirk" (idle 0.2). A face rig's smirk is its rest, baked by bake_morphs; see below.
    "Blink": {"eyes_closed_l": 1.0, "eyes_closed_r": 1.0},
    "Speak": {"jaw_drop": 1.0},
}
FACE_RIG_REST_ALIASES = {"Ennix signature smirk": {"rest_neutral": -1.0}}
"""A face rig whose rest is an expression (Ennix's smirk) carries `rest_neutral`, the way back to the neutral face.
The game drives the smirk itself (idle 0.2, zeroed in the tomb scene), so the export makes the smirk as minus that
control and then bakes the neutral rest into the basis (`face_rig.export_rest`): in Unreal the head rests neutral at
0 and the game's own control brings the smirk. A recipe that bakes rest_neutral in bake_morphs fixes the smirk at
step 01 instead, and the game's control is then left unmade."""
FACE_RIG_NO_EQUIVALENT = {
    "nose-left-dilatation": "OpenXR face tracking has no nostril flare (1.4 mm on Remora)",
    "nose-right-dilatation": "OpenXR face tracking has no nostril flare (1.4 mm on Remora)",
}
FACE_RIG_REST_BAKED = ("the face rig's smirk is its rest, baked into the basis by bake_morphs "
                       "(rest_neutral 0.75 = smirk 0.25); leave rest_neutral out of bake_morphs for the game's control")


def _mirror(name: str) -> str:
    """The other side's name: MakeHuman's -left- and OpenXR's _l/_lb/_lt endings."""
    if "-left-" in name:
        return name.replace("-left-", "-right-")
    for left, right in (("_lb", "_rb"), ("_lt", "_rt"), ("_l", "_r")):
        if name.endswith(left):
            return name[: -len(left)] + right
    return name


FACE_RIG_ALIASES = {**{alias: dict(combo) for alias, combo in _LEFT_ALIASES.items()},
                    **{_mirror(alias): {_mirror(c): w for c, w in combo.items()}
                       for alias, combo in _LEFT_ALIASES.items()},
                    **_MOUTH_ALIASES, **_INSTALLED_HEAD_ALIASES}
"""The morph names the game's face component drives, made on a `rac face-rig` head from its OpenXR controls (step 05
adds them as morphs, so the game's blinks, expressions and lip-sync drive the head unchanged; a change reuses 01-04):
the MakeHuman names of the detailed rig (Remora) and the installed hero head's Blink and Speak. The OpenXR controls
stay on the mesh for live capture. Recipe `face.aliases`: "auto" (on for a face rig), false, or entries to change."""
FACE_RIG_DEPTH_OFFSET_CM = {"teeth": 0.2, "eyes": 0.0}
"""Pixel depth offset for a face rig's teeth and eyes in Unreal (centimetres). The browser draws teeth only over the
mouth bag; Unreal pushes the teeth this far back in depth instead, so a lip pressed up to that far through them still
covers them. Measured on Ennix (work/ennix-face-20261218/depthsplit.py): from the front, pokes stay under 1.3 mm,
and the bag sits within 2 mm behind 3-6% of the teeth (molars and gums, seen from the side). The eye has its socket
under 1 mm behind 9% of its surface, so any offset would sink it. The tongue never takes one: it comes out over the
lips. Three-quarter pokes in a wide smile with the jaw open (7-18 mm) are beyond any offset (docs/DECISIONS.md)."""

SCATTER_MASK_M = (0.02, 0.05)
"""No scatter within 2 cm of hair, full scatter from 5 cm (the wider band Mark picked over 1-3 cm)."""


def _engine_dir() -> str:
    """Where this workstation keeps the engine: RAC_UNREAL_ENGINE_DIR, else Epic's default install of UE 5.8."""
    return os.environ.get("RAC_UNREAL_ENGINE_DIR") or str(
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Epic Games" / "UE_5.8" / "Engine" / "Binaries" / "Win64")


def _game_project() -> str:
    """The game's .uproject: RAC_GAME_PROJECT, else Unreal's default project folder for whoever is signed in."""
    return os.environ.get("RAC_GAME_PROJECT") or str(
        Path.home() / "Documents" / "Unreal Projects" / "TheAetherWars" / "TheAetherWars.uproject")


UNREAL = {
    "game": "the_aether_wars",
    # where the engine and the game live differs by workstation; a recipe's "unreal" block overrides either
    "engine_dir": _engine_dir(),
    "project": _game_project(),
    "level": "/Game/MCP/L_AetherVault_MCP",
    "content_root": "/Game/RAC/GameReview",
    "player_blueprint": "/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter",
    "pawn_class": "TheAetherWarsCharacter",
    "resolution": [1440, 900],
    "walk_key": "LeftAlt",
    # the walk key's speed (cm/s); None: the speed the locomotion blend space plays the forward walk at, read at import
    # (Manny's walk: 300). Character02's 89.18 from before the game's Manny-first reset left Ennix 70% idle, a shuffle.
    "walk_speed": None,
    # the owner of the player's animations that have no Manny source (Aether push, left push, recall)
    "secondary_source_mesh": "/Game/Character02/Hero/SK_Character02_Hero",
    # "manny": Epic's Manny clips; "player": what the player plays now (the game hero's polished set), retargeted
    # from the player Blueprint's own mesh
    "animation_source": "manny",
    # the character's own calibration of the Manny retargeter (docs/GAME_REVIEW.md, "Retarget pose and gait style");
    # None keeps the installer's exact copy of Manny's joint angles
    "retarget_pose": None,
    # a per-frame gait layer on retargeted clips, by source clip name pattern (first match wins); None adds nothing
    "gait_style": None,
    # fit the glide clip's hands to the Sailwing's handles, and hang the glider for them
    "glider_grip": True,
    # the clip (and its body) whose hands are on those handles: the one the game's Tools/SailwingInstall.py posed the
    # glider with. Not whoever the hero is now: Ennix's glide spreads his arms, and Remora copied it (2026-12-21)
    # flight_offset is where the glider hung for those hands (x, y, z, then the turn as a quaternion). Read off the
    # player it was right only until a character was installed with a glider of its own: the next build then moved the
    # glider twice, and Ennix's handles hung 4 cm under his fists (2026-12-22)
    "glider_reference": {"clip": "/Game/Character02/Hero/Animations/Character02_AW_Glide",
                         "mesh": "/Game/Character02/Hero/SK_Character02_Hero",
                         "flight_offset": [111.33653451603983, -9.125605409147177, 0.0017517970525560145,
                                           0.41080881466969943, 0.5807317405786677, 0.3686006491614564,
                                           0.5984315539072961]},
    # where the climbing component holds this character's body on walls and ledges, so her hands meet them (CLIMB_REACH);
    # "auto" works them out from its own hang and climb poses (climb_reach.py); None keeps the game's numbers
    "climb_reach": "auto",
    # the coat block's physics, passed to the game's Tools/CoatPhysics.py builder (COAT_PHYSICS); None keeps its own
    "coat_physics": None,
}

ARM_JOINTS = ("template", "measured", "measured_shoulder")
"""How the landmark step places the arm's joints. template: the elbow halfway down a template arm, the hand as the outer
10.5% of the height (the original route, kept so earlier builds can be repeated). measured: the elbow where the arm's
centreline bends and the wrist just past the forearm's thinnest girth, the same share of the arm on both sides.
The template put Remora's elbow joint 8 cm below her elbow, which Mark saw as "an extra bone" (2026-11-10).
measured_shoulder: the same, and the shoulder joint found in the shoulder (as far under its top as in from its side,
on the upper arm's own centreline) instead of at a share of the height and of Manny's width; the template put
Remora's 2 cm low and 2-5 cm too far out, and Mark saw the shoulder "just bending wrong" (2026-11-10)."""
ARM_JOINTS_DEFAULT = "measured_shoulder"
"""Mark passed Remora V25, built with measured_shoulder, in the game on 2026-11-10 ("Looks right"), so a recipe that
does not say gets every arm joint measured. A job written before the setting existed was a template rig
(ARM_JOINTS[0]); same_rig_inputs reads it that way, so it cannot be reused for a measured build by mistake."""

CLIMB_REACH = {"hang_feet_below_lip": (150.0, 260.0), "hang_distance": (40.0, 120.0), "wall_distance": (40.0, 100.0)}
"""The game's climbing component (UClimbingComponent) places the body by three numbers matched to the hero's reach in
the traversal clips: feet below a ledge's lip in a hang (hero 207 cm), capsule centre off the face in a hang (82) and
on a wall (62). A character with shorter arms and torso plays the same clips with her hands short of the lip, so her
own numbers go here; the review sets them on the player's component for the session. The capsule is 35 cm wide, so
the distances stay above 40. Remora (Mark, 2026-11-10): 193.5, 74.5, 57."""

COAT_PHYSICS = {"cone_deg": (3.0, 45.0), "drag": (0.0, 1.0), "inertia": (0.0, 1.0), "spring": (0.0, 1000.0),
                "damping": (0.0, 1.0), "acc_clamp": (0.0, 5000.0)}
"""The game's coat physics (Tools/CoatPhysics.py build_anim_dynamics_abp) as a review sets it: each chain segment may
turn cone_deg from its parent, drag and inertia scale how much the pawn's velocity and acceleration reach the coat
(acceleration clamped to acc_clamp cm/s^2), and the spring (with damping) pulls each segment back down the chain. The
game's own values (30, 0.5, 0.6, 40, 0.6, 2500) were tuned in a sprint start and stop; three segments of 30 degrees
let Ennix's skirt turn flat as a plate at a jump's take-off (2026-12-19). Built into the review's own AnimBP; the
game's files are not touched."""

PITCH_BONES = ("spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02", "head")
GAIT_OPS = {"hip_roll": (0.5, 3.0), "hip_yaw": (0.5, 3.0), "hip_shift": (0.5, 3.0), "narrow_cm": (0.0, 6.0),
            "swing_clear": (0.0, 1.0), "arm_in": (-30.0, 30.0), "upright": (-15.0, 15.0), "elbow_bend": (0.5, 1.2),
            "finger_relax": (0.0, 1.0), "toe_in_l": (-30.0, 45.0), "toe_in_r": (-30.0, 45.0)}

FACE_VIEWS = (("front", 0, -2), ("three_quarter", 35, -2), ("front_low", 0, 10))
BODY_VIEWS = (("front", 0), ("three_quarter", 45), ("side", 90), ("back", 180))

_NAME = re.compile(r"^[A-Z][A-Za-z0-9]{1,31}$")
_VERSION = re.compile(r"^V[0-9]{1,3}$")
_LOOK = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


class GameReviewError(ValueError):
    """A recipe that cannot be run; nothing is started in its place."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def smoothstep(value: float, low: float, high: float) -> float:
    """0 below low, 1 above high, the cubic in between (the mask and weight blends use it)."""
    if high <= low:
        raise GameReviewError("smoothstep needs low < high")
    t = min(max((value - low) / (high - low), 0.0), 1.0)
    return t * t * (3 - 2 * t)


def head_chain(chin_z: float, height_m: float, settings: dict[str, float] | None = None) -> dict[str, float]:
    """Absolute heights for the head -> neck_02 -> neck_01 tent weights, from the measured chin."""
    s = {**HEAD_WEIGHTS, **(settings or {})}
    scale = height_m / 1.7
    chain = {
        "head": chin_z - s["head_below_chin_m"] * scale,
        "neck_02": chin_z - s["neck_02_below_chin_m"] * scale,
        "neck_01": chin_z - s["neck_01_below_chin_m"] * scale,
        "keep_below": chin_z - s["keep_below_chin_m"] * scale,
    }
    if not chain["head"] > chain["neck_02"] > chain["neck_01"] > chain["keep_below"]:
        raise GameReviewError("head weights must step down: head > neck_02 > neck_01 > keep_below")
    return chain


def chain_weights(z: float, chain: dict[str, float]) -> dict[str, float]:
    """Tent weights by height along head -> neck_02 -> neck_01 (each sums to 1)."""
    zh, z2, z1 = chain["head"], chain["neck_02"], chain["neck_01"]
    if z >= zh:
        return {"head": 1.0}
    if z >= z2:
        t = (z - z2) / (zh - z2)
        return {"head": t, "neck_02": 1 - t}
    if z >= z1:
        t = (z - z1) / (z2 - z1)
        return {"neck_02": t, "neck_01": 1 - t}
    return {"neck_01": 1.0}


def blend_weights(z: float, old: dict[str, float], chain: dict[str, float]) -> dict[str, float] | None:
    """The new weights for a skin vertex at height z, or None to leave it as it was (below keep_below).

    Between keep_below and the neck_01 height the chain fades in over the old weights, so the collar seam the
    rig bound stays where it was.
    """
    if z < chain["keep_below"]:
        return None
    s = smoothstep(z, chain["keep_below"], chain["neck_01"])
    total = sum(old.values()) or 1.0
    new = {bone: (1 - s) * weight / total for bone, weight in old.items()}
    for bone, weight in chain_weights(z, chain).items():
        new[bone] = new.get(bone, 0.0) + s * weight
    return {bone: weight for bone, weight in new.items() if weight > 1e-4}


def follow_neck(old: dict[str, float], neck: dict[str, float], distance_m: float,
                hold_m: float = 0.004, free_m: float = 0.03) -> dict[str, float]:
    """A collar's weights beside the neck it is sewn to, `distance_m` from that seam: the neck's own on the seam, its own again
    `free_m` away. The neck follows the head and a shirt the chest, so the seam between them opened when he turned his head."""
    s = smoothstep(distance_m, hold_m, free_m)
    total, whole = sum(old.values()) or 1.0, sum(neck.values()) or 1.0
    new = {bone: s * weight / total for bone, weight in old.items()}
    for bone, weight in neck.items():
        new[bone] = new.get(bone, 0.0) + (1 - s) * weight / whole
    return {bone: weight for bone, weight in new.items() if weight > 1e-4}


def face_rig_info(source: Path) -> dict[str, Any] | None:
    """What step 01 and the import need from a `rac face-rig` GLB's extras (None for any other source)."""
    try:
        with open(source, "rb") as handle:
            head = handle.read(20)
            if len(head) < 20 or head[:4] != b"glTF":
                return None
            length = int.from_bytes(head[12:16], "little")
            doc = json.loads(handle.read(length))
    except (OSError, ValueError):
        return None
    rig = (doc.get("extras") or {}).get("rac_face_rig")
    if not isinstance(rig, dict):
        return None
    materials = [m.get("name", "") for m in doc.get("materials", [])]
    by_node = {}
    for node in doc.get("nodes", []):
        if "mesh" in node:
            prims = doc["meshes"][node["mesh"]].get("primitives", [])
            by_node[node.get("name", "")] = sorted({materials[p["material"]] for p in prims if "material" in p})
    mouth, eyes = rig.get("mouth_mask") or {}, rig.get("eye_mask") or {}
    skin = mouth.get("node")
    pick = lambda names: sorted({m for n in names for m in by_node.get(n, [])})  # noqa: E731
    controls = sorted({n for mesh in doc.get("meshes", []) for n in (mesh.get("extras") or {}).get("targetNames", [])})
    return {"version": rig.get("version"), "controls": controls,
            "rest_label": rig.get("rest_label"),
            "head_part_materials": pick(n for n in rig.get("head_parts", []) if n != skin),
            "teeth_materials": pick(mouth.get("teeth", [])),
            "tongue_materials": pick(["Tongue"]),
            "eye_materials": pick(eyes.get("eyes", [])),
            "own_teeth": (rig.get("teeth_fit") or {}) == {"back_mm": 0, "scale_xz": 1}}


def material_kind(name: str, job: dict[str, Any]) -> str | None:
    """'skin', 'rigid' (head-only) or None (left to the rig), by the job's material lists."""
    if name in job["skin_materials"]:
        return "skin"
    if any(part.lower() in name.lower() for part in job["rigid_head_materials"]):
        return "rigid"
    return None


def is_hair(name: str, job: dict[str, Any]) -> bool:
    hair = job.get("hair_materials")
    if hair:
        return name in hair
    lowered = name.lower()
    return "hair" in lowered or "scalp" in lowered


def _number(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= float(value) <= high:
        raise GameReviewError(f"{label} must be a number in [{low}, {high}], not {value!r}")
    return float(value)


def _retarget_pose(raw: Any) -> dict[str, Any] | None:
    """clavicles: 'manny' (the installer's exact copy) or 'own_rest' (her collarbones keep their modelled rest and the
    upper arms are re-aimed so the arms still hang as Manny's); clavicle_drop lowers them further (degrees);
    pitch tilts spine/neck bones in the retarget pose (degrees, + bends forward)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise GameReviewError("unreal.retarget_pose must be an object")
    out: dict[str, Any] = {"clavicles": "manny", "clavicle_drop": 0.0, "pitch": {}}
    for key, value in raw.items():
        if key == "clavicles":
            if value not in ("manny", "own_rest"):
                raise GameReviewError("unreal.retarget_pose.clavicles must be manny or own_rest")
            out[key] = value
        elif key == "clavicle_drop":
            out[key] = _number(value, "unreal.retarget_pose.clavicle_drop", -20, 20)
        elif key == "pitch":
            if not isinstance(value, dict):
                raise GameReviewError("unreal.retarget_pose.pitch must map bone names to degrees")
            for bone, degrees in value.items():
                if bone not in PITCH_BONES:
                    raise GameReviewError(f"unreal.retarget_pose.pitch: {bone!r} is not one of {', '.join(PITCH_BONES)}")
                out["pitch"][bone] = _number(degrees, f"unreal.retarget_pose.pitch.{bone}", -15, 15)
        else:
            raise GameReviewError(f"unreal.retarget_pose has an unknown setting {key!r}")
    if out["clavicle_drop"] and out["clavicles"] != "own_rest":
        raise GameReviewError("unreal.retarget_pose.clavicle_drop needs clavicles own_rest")
    return out


def _gait_style(raw: Any) -> dict[str, dict[str, float]] | None:
    """Source clip name pattern (fnmatch, first match wins) -> gait operations (GAIT_OPS ranges)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw:
        raise GameReviewError("unreal.gait_style must map clip name patterns to settings")
    out: dict[str, dict[str, float]] = {}
    for pattern, ops in raw.items():
        if not isinstance(pattern, str) or not pattern.strip():
            raise GameReviewError("unreal.gait_style patterns must be clip names or fnmatch patterns")
        if not isinstance(ops, dict) or not ops:
            raise GameReviewError(f"unreal.gait_style.{pattern} must be an object of settings")
        out[pattern] = {}
        for key, value in ops.items():
            if key not in GAIT_OPS:
                raise GameReviewError(f"unreal.gait_style.{pattern} has an unknown setting {key!r}")
            out[pattern][key] = _number(value, f"unreal.gait_style.{pattern}.{key}", *GAIT_OPS[key])
    return out


def _coat_physics_settings(raw: Any, where: str) -> dict[str, float]:
    if not isinstance(raw, dict) or not raw:
        raise GameReviewError(f"{where} must set at least one of {', '.join(COAT_PHYSICS)}")
    out: dict[str, float] = {}
    for key, value in raw.items():
        if key not in COAT_PHYSICS:
            raise GameReviewError(f"{where} has an unknown setting {key!r}")
        out[key] = _number(value, f"{where}.{key}", *COAT_PHYSICS[key])
    return out


def _coat_physics(raw: Any, chain_groups: set[str]) -> dict[str, Any] | None:
    """The coat physics settings this character changes, any left out keeping the game's; `groups` sets a chain
    group's own (front for front_l and front_r) over those."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise GameReviewError(f"unreal.coat_physics must set at least one of {', '.join(COAT_PHYSICS)} or groups")
    groups = raw.get("groups")
    shared = {k: v for k, v in raw.items() if k != "groups"}
    out: dict[str, Any] = _coat_physics_settings(shared, "unreal.coat_physics") if shared or groups is None else {}
    if groups is not None:
        if not isinstance(groups, dict) or not groups:
            raise GameReviewError("unreal.coat_physics.groups must map chain groups to settings")
        for group, settings in groups.items():
            if group not in chain_groups:
                raise GameReviewError(f"unreal.coat_physics.groups has {group!r}, which is not one of the coat's "
                                      f"chain groups ({', '.join(sorted(chain_groups))})")
        out["groups"] = {group: _coat_physics_settings(settings, f"unreal.coat_physics.groups.{group}")
                         for group, settings in groups.items()}
    return out


def _glider_reference(raw: Any) -> None:
    """Whose hands the glider was posed for: their clip and body, and (flight_offset) where it hung for them."""
    if raw is None:
        return
    unknown = sorted(set(raw) - {"clip", "mesh", "flight_offset"}) if isinstance(raw, dict) else ["not an object"]
    if unknown:
        raise GameReviewError(f"unreal.glider_reference takes clip, mesh and flight_offset, not {unknown}")
    offset = raw.get("flight_offset")
    if offset is None:
        return
    if not isinstance(offset, list) or len(offset) != 7:
        raise GameReviewError("unreal.glider_reference.flight_offset must be [x, y, z, qx, qy, qz, qw]")
    for value in offset[:3]:
        _number(value, "unreal.glider_reference.flight_offset x, y, z", -500.0, 500.0)
    turn = sum(_number(value, "unreal.glider_reference.flight_offset turn", -1.0, 1.0) ** 2 for value in offset[3:])
    if abs(turn - 1.0) > 0.01:
        raise GameReviewError("unreal.glider_reference.flight_offset's turn must be a unit quaternion")


def _climb_reach(raw: Any) -> dict[str, float] | str | None:
    """The climbing component settings this character changes (centimetres); any left out keep the hero's. "auto" is
    worked out at import."""
    if raw is None or raw == "auto":
        return raw
    if not isinstance(raw, dict) or not raw:
        raise GameReviewError(f"unreal.climb_reach must set at least one of {', '.join(CLIMB_REACH)}")
    out: dict[str, float] = {}
    for key, value in raw.items():
        if key not in CLIMB_REACH:
            raise GameReviewError(f"unreal.climb_reach has an unknown setting {key!r}")
        out[key] = _number(value, f"unreal.climb_reach.{key}", *CLIMB_REACH[key])
    return out


def _look(raw: Any, label: str) -> dict[str, Any]:
    """A named alternative look: per-slot-kind material overrides (skin / hair / slot name)."""
    if not isinstance(raw, dict) or not raw:
        raise GameReviewError(f"look {label} must map 'skin', 'hair' or a slot name to settings")
    out: dict[str, Any] = {}
    for target, settings in raw.items():
        if not isinstance(settings, dict):
            raise GameReviewError(f"look {label}.{target} must be an object of material settings")
        clean: dict[str, Any] = {}
        for key, value in settings.items():
            if key in ("roughness", "specular", "saturation", "albedo", "scatter", "normal_strength"):
                clean[key] = _number(value, f"look {label}.{target}.{key}", 0.0, 2.0)
            elif key in ("subsurface", "scatter_mask"):
                if not isinstance(value, bool):
                    raise GameReviewError(f"look {label}.{target}.{key} must be true or false")
                clean[key] = value
            elif key in ("roughness_from_texture", "specular_from_base"):
                if not isinstance(value, bool):
                    raise GameReviewError(f"look {label}.{target}.{key} must be true or false")
                clean[key] = value
            elif key == "shading":
                if value not in ("default", "hair"):      # cloth: its Cloth amount pin is not exposed to Python
                    raise GameReviewError(f"look {label}.{target}.shading must be default or hair")
                clean[key] = value
            elif key == "base_color":      # one linear colour in place of the slot's own (its texture's alpha still cuts)
                if (not isinstance(value, list) or len(value) != 3
                        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1
                                   for v in value)):
                    raise GameReviewError(f"look {label}.{target}.base_color must be three numbers in [0, 1]")
                clean[key] = [float(v) for v in value]
            elif key == "base_tint":
                if (not isinstance(value, list) or len(value) != 3
                        or not all(isinstance(v, (int, float)) and 0 <= v <= 2 for v in value)):
                    raise GameReviewError(f"look {label}.{target}.base_tint must be three numbers in [0, 2]")
                clean[key] = [float(v) for v in value]
            elif key == "cloth_tint":      # recolours grey and blue cloth; gold, leather and teal detail keep their paint
                if not isinstance(value, dict) or set(value) != {"amount", "tint"}:
                    raise GameReviewError(f"look {label}.{target}.cloth_tint needs exactly amount and tint")
                tint = value["tint"]
                if not isinstance(tint, list) or len(tint) != 3:
                    raise GameReviewError(f"look {label}.{target}.cloth_tint.tint must be three numbers in [0, 4]")
                clean[key] = {"amount": _number(value["amount"], f"look {label}.{target}.cloth_tint.amount", 0.0, 1.0),
                              "tint": [_number(v, f"look {label}.{target}.cloth_tint.tint", 0.0, 4.0) for v in tint]}
            else:
                raise GameReviewError(f"look {label}.{target} has an unknown setting {key!r}")
        out[target] = clean
    return out


def resolve(recipe_path: Path, output_directory: Path, repo_root: Path) -> dict[str, Any]:
    """Validate a recipe and return the job: every default filled in, every path absolute and hashed."""
    recipe_path = Path(recipe_path).resolve()
    try:
        recipe = json.loads(recipe_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as problem:
        raise GameReviewError(f"cannot read the recipe {recipe_path}: {problem}") from problem
    if recipe.get("schema") != RECIPE_SCHEMA:
        raise GameReviewError(f"recipe schema must be {RECIPE_SCHEMA}")
    known = {"schema", "name", "version", "source", "source_sha256", "skin_materials", "hair_materials", "bind",
             "hand_fit", "arm_joints", "drawn_points", "body_fit", "hair_motion", "face", "teeth_look", "closed_lids", "mouth",
             "rigid_head_materials", "bake_morphs", "head_weights", "scatter_mask_m", "skin_look", "hair_look",
             "looks", "height_cm", "manny_refpose", "unreal", "character_tier", "coat", "reshape", "notes",
             "face_bones", "vertex_skin_materials", "portrait_fit", "clear_face_ink",
             "material_look", "two_sided_materials"}
    unknown = sorted(set(recipe) - known)
    if unknown:
        raise GameReviewError(f"unknown recipe fields: {', '.join(unknown)}")
    name, version = recipe.get("name"), recipe.get("version")
    if not isinstance(name, str) or not _NAME.match(name):
        raise GameReviewError("name must be a CamelCase identifier such as Remora")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise GameReviewError("version must look like V1, V2, ...")

    def locate(value: Any, label: str) -> Path:
        if not isinstance(value, str) or not value:
            raise GameReviewError(f"{label} must be a path")
        path = Path(value)
        for base in (recipe_path.parent, repo_root):
            candidate = path if path.is_absolute() else base / path
            if candidate.exists():
                return candidate.resolve()
        raise GameReviewError(f"{label} does not exist: {value}")

    tier = recipe.get("character_tier")
    if tier is not None:
        # the rig gate's triangle ceiling (profiles/triangle-budgets.json); without one the profile's flat budget holds
        from .budgets import BudgetError, character_tier
        try:
            tier = character_tier(tier=str(tier))[0]["id"]
        except BudgetError as problem:
            raise GameReviewError(str(problem)) from problem
    source = locate(recipe.get("source"), "source")
    if source.suffix.lower() != ".glb":
        raise GameReviewError("source must be a .glb (the polished character)")
    source_hash = sha256(source)
    if recipe.get("source_sha256") and recipe["source_sha256"].lower() != source_hash:
        raise GameReviewError(f"source hash {source_hash} differs from the recipe's {recipe['source_sha256']}")
    skin = recipe.get("skin_materials")
    if not isinstance(skin, list) or not skin or not all(isinstance(s, str) and s for s in skin):
        raise GameReviewError("skin_materials must list the skin slot names (for example ['skin'])")
    hair = recipe.get("hair_materials", [])
    if not isinstance(hair, list) or not all(isinstance(s, str) and s for s in hair):
        raise GameReviewError("hair_materials must be a list of slot names (or omitted to match hair/scalp)")
    rig = face_rig_info(source)
    vertex_skin = recipe.get("vertex_skin_materials", [])
    if (not isinstance(vertex_skin, list) or any(name not in skin for name in vertex_skin)
            or (vertex_skin and not rig)):
        raise GameReviewError("vertex_skin_materials must list skin slots on a rac face-rig source")
    face_bones = recipe.get("face_bones", False)
    if not isinstance(face_bones, bool) or (face_bones and not rig):
        raise GameReviewError("face_bones must be a boolean and requires a rac face-rig source when enabled")
    fit = recipe.get("portrait_fit", {})
    limits = {"shorten_neck_m": .035, "eye_rim_m": .006, "blink_m": .006, "canine_inset_m": .008}
    if not isinstance(fit, dict) or set(fit) - limits.keys() or (fit and not face_bones):
        raise GameReviewError("portrait_fit requires face_bones and only supports " + ", ".join(limits))
    fit = {k: _number(v, f"portrait_fit.{k}", 0., limits[k]) for k, v in fit.items()}
    clear_ink = recipe.get("clear_face_ink", False)
    if not isinstance(clear_ink, bool) or (clear_ink and not face_bones):
        raise GameReviewError("clear_face_ink must be boolean and needs face_bones")
    # the outline inside the lips hides the teeth of any face-rig character that talks: gone unless the recipe says false
    clear_mouth_ink = bool(rig and rig["teeth_materials"]) and recipe.get("clear_face_ink", True)
    rigid = recipe.get("rigid_head_materials", list(RIGID_HEAD_MATERIALS))
    if rig and "rigid_head_materials" not in recipe:     # the rig lists what turns with the head
        rigid = rigid + [m for m in rig["head_part_materials"] if m not in skin and m not in rigid]
    if not isinstance(rigid, list) or not all(isinstance(s, str) and s for s in rigid):
        raise GameReviewError("rigid_head_materials must be a list of name substrings")
    bake = recipe.get("bake_morphs", {})
    if not isinstance(bake, dict):
        raise GameReviewError("bake_morphs must map morph names to weights")
    bake = {str(k): _number(v, f"bake_morphs.{k}", -1.0, 1.0) for k, v in bake.items()}
    weights = dict(HEAD_WEIGHTS)
    for key, value in (recipe.get("head_weights") or {}).items():
        if key not in HEAD_WEIGHTS:
            raise GameReviewError(f"head_weights has an unknown setting {key!r}")
        weights[key] = _number(value, f"head_weights.{key}", 0.0, 0.3)
    head_chain(1.5, 1.7, weights)      # refuses a chain that does not step down
    bind = dict(BIND)
    for key, value in (recipe.get("bind") or {}).items():
        if key == "method":
            if value not in ("voxel_heat", "rig"):
                raise GameReviewError("bind.method must be voxel_heat or rig")
            bind[key] = value
        elif key == "voxel_m":
            bind[key] = _number(value, "bind.voxel_m", 0.002, 0.02)
        elif key == "hole_cap_ratio":           # the stand-in caps a hole up to this share of its piece (0 = off)
            bind[key] = _number(value, "bind.hole_cap_ratio", 0, 1)
        elif key == "shoulder_release_cm":      # collarbone weight on the upper arm moves to the arm (0 = off)
            bind[key] = _number(value, "bind.shoulder_release_cm", 0, 10)
        elif key == "hip_release_cm":           # thigh weight on the buttock moves to the pelvis (0 = off)
            bind[key] = _number(value, "bind.hip_release_cm", 0, 30)
        elif key == "waist_hold_cm":           # thigh weight this far above the hip joints is the pelvis' (0 = off)
            bind[key] = _number(value, "bind.waist_hold_cm", 0, 15)
        elif key == "hip_release_take":
            bind[key] = _number(value, "bind.hip_release_take", 0, 1)
        elif key == "layer_follow_mm":          # an outfit layer under another takes its weights (0 = off)
            bind[key] = _number(value, "bind.layer_follow_mm", 0, 30)
        elif key == "armhole_hold_cm":          # the outfit round a bare arm's shoulder stays with the torso (0 = off)
            bind[key] = _number(value, "bind.armhole_hold_cm", 0, 8)
        elif key == "limb_enclosure_cm":        # forearm and hand weights only where a garment wraps them (0 = off)
            bind[key] = _number(value, "bind.limb_enclosure_cm", 0, 30)
        elif key == "upperarm_reach_cm":        # upper-arm weight only this near the upper arm's bone (0 = off)
            bind[key] = _number(value, "bind.upperarm_reach_cm", 0, 30)
        elif key == "sleeve_hold_cm":           # a sleeved coat's side stays with the torso under a raised arm (0 = off)
            bind[key] = _number(value, "bind.sleeve_hold_cm", 0, 20)
        elif key == "leg_split_cm":             # each half of an apron rides its own leg, blended this near the middle (0 = off)
            bind[key] = _number(value, "bind.leg_split_cm", 0, 20)
        else:
            raise GameReviewError(f"bind has an unknown setting {key!r}")
    if bind["method"] != "voxel_heat":
        asked = [key for key in _VOXEL_ONLY if key != "hip_release_take" and (recipe.get("bind") or {}).get(key)]
        if asked:
            raise GameReviewError("bind.hole_cap_ratio, shoulder_release_cm, hip_release_cm, layer_follow_mm, "
                                  "armhole_hold_cm, limb_enclosure_cm, upperarm_reach_cm, waist_hold_cm, "
                                  "sleeve_hold_cm and leg_split_cm reshape the voxel_heat weights: use method voxel_heat")
        for key in _VOXEL_ONLY:      # the defaults are voxel_heat's; the rig's own weights are kept as they are
            bind.pop(key, None)
    from reference_asset_compiler import body_reshape      # numpy, only when resolving
    try:
        reshape = body_reshape.validate(recipe.get("reshape"))
    except body_reshape.ReshapeError as problem:
        raise GameReviewError(str(problem)) from problem
    if reshape and bind["method"] != "voxel_heat":
        raise GameReviewError("reshape runs in the voxel_heat bind, before its weights: use bind.method voxel_heat")
    motion = dict(HAIR_MOTION)
    for key, value in (recipe.get("hair_motion") or {}).items():
        if key == "enabled":
            if not isinstance(value, bool):
                raise GameReviewError("hair_motion.enabled must be true or false")
            motion[key] = value
        elif key in ("sway_m", "lift_m", "free_from_m", "free_at_m"):
            motion[key] = _number(value, f"hair_motion.{key}", 0.0, 0.2)
        else:
            raise GameReviewError(f"hair_motion has an unknown setting {key!r}")
    if motion["free_from_m"] >= motion["free_at_m"]:
        raise GameReviewError("hair_motion.free_from_m must be below free_at_m")
    coat = recipe.get("coat")
    if coat is not None:
        try:
            _coat_profile(repo_root).resolve_coat(coat)
        except ValueError as problem:
            raise GameReviewError(f"coat: {problem}") from problem
    face = {"mouth_morph_gain": dict(FACE["mouth_morph_gain"])}
    raw_face = recipe.get("face") or {}
    if not isinstance(raw_face, dict):
        raise GameReviewError("face must be an object (mouth_morph_gain, aliases, depth_offset_cm)")
    aliases_setting: Any = "auto"
    depth = dict(FACE_RIG_DEPTH_OFFSET_CM)
    if rig and rig["own_teeth"]:      # GNM's teeth behind GNM's own lips: none poke through, and pushed back they sink into the tongue
        depth["teeth"] = 0.0
    for key, value in raw_face.items():
        if key == "aliases":
            aliases_setting = value
            continue
        if key == "depth_offset_cm":
            if not isinstance(value, dict) or set(value) - set(depth):
                raise GameReviewError("face.depth_offset_cm takes teeth and eyes (centimetres)")
            depth.update({k: _number(v, f"face.depth_offset_cm.{k}", 0.0, 2.0) for k, v in value.items()})
            continue
        if key != "mouth_morph_gain":
            raise GameReviewError(f"face has an unknown setting {key!r}")
        if not isinstance(value, dict) or not all(isinstance(k, str) and k for k in value):
            raise GameReviewError("face.mouth_morph_gain must map morph names to gains")
        face["mouth_morph_gain"] = {k: _number(v, f"face.mouth_morph_gain.{k}", 0.0, 4.0) for k, v in value.items()}
    rest_controls = sorted({c for combo in FACE_RIG_REST_ALIASES.values() for c in combo})
    rest_alias = bool(rig) and all(c in rig["controls"] and c not in bake for c in rest_controls)
    if aliases_setting is False:
        aliases: dict[str, dict[str, float]] = {}
    elif aliases_setting == "auto" or isinstance(aliases_setting, dict):
        aliases = {k: dict(v) for k, v in FACE_RIG_ALIASES.items()} if rig else {}
        if rest_alias:
            aliases.update({k: dict(v) for k, v in FACE_RIG_REST_ALIASES.items()})
        for alias, combo in (aliases_setting if isinstance(aliases_setting, dict) else {}).items():
            if not isinstance(combo, dict) or not combo or not all(isinstance(c, str) and c for c in combo):
                raise GameReviewError(f"face.aliases.{alias} must map OpenXR controls to weights")
            aliases[alias] = {c: _number(w, f"face.aliases.{alias}.{c}", -2.0, 2.0) for c, w in combo.items()}
        if rig:
            unknown_controls = sorted({c for combo in aliases.values() for c in combo} - set(rig["controls"]))
            if unknown_controls:
                raise GameReviewError("face.aliases name controls the face rig does not have: "
                                      + ", ".join(unknown_controls))
    else:
        raise GameReviewError("face.aliases must be auto, false or an object of alias -> {control: weight}")
    if rig:      # rac face-rig already fitted the teeth and repainted the lids against its own blink
        for key in ("closed_lids", "mouth"):
            setting = (recipe.get(key) or {}).get("clear" if key == "closed_lids" else "fit", "auto")
            if setting == "auto":
                recipe = {**recipe, key: {**(recipe.get(key) or {}), "clear" if key == "closed_lids" else "fit": False}}
    lids = dict(CLOSED_LIDS)
    for key, value in (recipe.get("closed_lids") or {}).items():
        if key == "clear":
            if not (isinstance(value, bool) or value == "auto"):
                raise GameReviewError("closed_lids.clear must be true, false or auto")
            lids[key] = value
        elif key in ("stretch", "seen_open", "lash_band_m"):
            high = 0.01 if key == "lash_band_m" else 50.0
            if (not isinstance(value, list) or len(value) != 2
                    or not _number(value[0], f"closed_lids.{key}[0]", 0, high)
                    < _number(value[1], f"closed_lids.{key}[1]", 0, high)):
                raise GameReviewError(f"closed_lids.{key} must be [low, high] with low < high")
            lids[key] = [float(value[0]), float(value[1])]
        else:
            raise GameReviewError(f"closed_lids has an unknown setting {key!r}")
    mouth = dict(MOUTH)
    limits = {"show_m": (-0.005, 0.005), "tongue_follow": (0.0, 1.0), "max_shift_m": (0.0, 0.02),
              "rest_tolerance": (0.0, 0.1)}
    for key, value in (recipe.get("mouth") or {}).items():
        if key == "fit":
            if not (isinstance(value, bool) or value == "auto"):
                raise GameReviewError("mouth.fit must be true, false or auto")
            mouth[key] = value
        elif key in limits:
            mouth[key] = _number(value, f"mouth.{key}", *limits[key])
        else:
            raise GameReviewError(f"mouth has an unknown setting {key!r}")
    hand_fit = recipe.get("hand_fit", True)
    if not isinstance(hand_fit, bool):
        raise GameReviewError("hand_fit must be true or false")
    body_fit = recipe.get("body_fit", "auto")
    if body_fit != "auto" and not isinstance(body_fit, bool):
        raise GameReviewError("body_fit must be true, false or auto")
    from .body_fit import not_ready        # here: Blender's own Python reads this module without scipy or Pillow
    why_not = not_ready()
    if body_fit is True and why_not:
        raise GameReviewError(f"body_fit is true, but {why_not}")
    arm_joints = recipe.get("arm_joints", ARM_JOINTS_DEFAULT)
    if arm_joints not in ARM_JOINTS:
        raise GameReviewError(f"arm_joints must be one of {', '.join(ARM_JOINTS)}")
    drawn = locate(recipe["drawn_points"], "drawn_points") if recipe.get("drawn_points") else None
    if drawn and json.loads(drawn.read_text(encoding="utf-8-sig")).get("schema") != DRAWN_POINTS_SCHEMA:
        raise GameReviewError(f"drawn_points must be the points.json of scripts/drawn_character ({DRAWN_POINTS_SCHEMA})")
    mask = recipe.get("scatter_mask_m", list(SCATTER_MASK_M))
    if (not isinstance(mask, list) or len(mask) != 2
            or not 0 <= _number(mask[0], "scatter_mask_m[0]", 0, 0.2) < _number(mask[1], "scatter_mask_m[1]", 0, 0.2)):
        raise GameReviewError("scatter_mask_m must be [near, far] metres with near < far")
    skin_look = {**SKIN_LOOK, **(_look({"skin": recipe["skin_look"]}, "skin_look")["skin"]
                                 if recipe.get("skin_look") else {})}
    hair_look = {**HAIR_LOOK, **(_look({"hair": recipe["hair_look"]}, "hair_look")["hair"]
                                 if recipe.get("hair_look") else {})}
    teeth_look = {**TEETH_LOOK, **(_look({"teeth": recipe["teeth_look"]}, "teeth_look")["teeth"]
                                   if recipe.get("teeth_look") else {})}
    material_look = _look(recipe["material_look"], "material_look") if recipe.get("material_look") else {}
    if rig and recipe.get("teeth_look"):      # a face rig's teeth and tongue are slots of their own, lit as the recipe asks for teeth
        asked = {k: teeth_look[k] for k in ("roughness", "specular", "albedo") if k in recipe["teeth_look"]}
        for slot in rig["teeth_materials"]:
            material_look[slot] = {**asked, **material_look.get(slot, {})}
        for slot in rig["tongue_materials"]:      # enamel in the lips' shadow wants lifting, a tongue does not
            material_look[slot] = {**{k: v for k, v in asked.items() if k != "albedo"}, **material_look.get(slot, {})}
    two_sided = recipe.get("two_sided_materials", [])
    if not isinstance(two_sided, list) or not all(isinstance(s, str) and s for s in two_sided):
        raise GameReviewError("two_sided_materials must be a list of slot names")
    looks = {}
    for label, raw in (recipe.get("looks") or {}).items():
        if not _LOOK.match(label) or label == "default":
            raise GameReviewError(f"look name {label!r} must be lower_snake_case and not 'default'")
        looks[label] = _look(raw, label)
    if len(looks) > 6:
        raise GameReviewError("at most six looks per run (each adds a set of closeups)")
    height = recipe.get("height_cm", [150, 200])
    if (not isinstance(height, list) or len(height) != 2
            or not 10 <= _number(height[0], "height_cm[0]", 10, 400) < _number(height[1], "height_cm[1]", 10, 400)):
        raise GameReviewError("height_cm must be [low, high] centimetres")
    unreal = dict(UNREAL)
    for key, value in (recipe.get("unreal") or {}).items():
        if key not in UNREAL:
            raise GameReviewError(f"unreal has an unknown setting {key!r}")
        unreal[key] = value
    if unreal["animation_source"] not in ("manny", "player"):
        raise GameReviewError("unreal.animation_source must be manny or player")
    if not isinstance(unreal["glider_grip"], bool):
        raise GameReviewError("unreal.glider_grip must be true or false")
    _glider_reference(unreal["glider_reference"])
    unreal["retarget_pose"] = _retarget_pose(unreal["retarget_pose"])
    unreal["gait_style"] = _gait_style(unreal["gait_style"])
    unreal["climb_reach"] = _climb_reach(unreal["climb_reach"])
    if unreal["walk_speed"] is not None:
        unreal["walk_speed"] = _number(unreal["walk_speed"], "unreal.walk_speed", 30.0, 600.0)
    if unreal["coat_physics"] is not None and recipe.get("coat") is None:
        raise GameReviewError("unreal.coat_physics tunes the coat block's chains: add a coat block")
    chain_groups = ({name.rsplit("_", 1)[0] for name in _coat_profile(repo_root).resolve_coat(recipe["coat"])["chains"]}
                    if recipe.get("coat") is not None else set())
    unreal["coat_physics"] = _coat_physics(unreal["coat_physics"], chain_groups)
    if unreal["animation_source"] == "player" and (unreal["retarget_pose"] or unreal["gait_style"]):
        raise GameReviewError("unreal.retarget_pose and gait_style calibrate the Manny retargeter: "
                              "use animation_source manny")
    if unreal["game"] != "the_aether_wars":
        raise GameReviewError("only the_aether_wars is wired (its player Blueprint, installer and clips)")
    if not str(unreal["content_root"]).startswith("/Game/"):
        raise GameReviewError("unreal.content_root must be under /Game/")
    refpose = recipe.get("manny_refpose")
    refpose_path = (locate(refpose, "manny_refpose") if refpose
                    else (repo_root / "work" / "_unreal" / "manny_refpose.json").resolve())

    out = Path(output_directory).resolve()
    dest = f"{unreal['content_root'].rstrip('/')}/{name}/{version}"
    job = {
        "schema": JOB_SCHEMA,
        "recipe": str(recipe_path),
        "recipe_sha256": sha256(recipe_path),
        "name": name,
        "version": version,
        "tag": f"{name}{version}",
        "source": str(source),
        "source_sha256": source_hash,
        "skin_materials": skin,
        "face_bones": face_bones,
        "portrait_fit": fit,
        "clear_face_ink": clear_ink,
        "clear_mouth_ink": clear_mouth_ink,
        "vertex_skin_materials": vertex_skin,
        "hair_materials": hair,
        "rigid_head_materials": rigid,
        "bake_morphs": bake,
        "bind": bind,
        "reshape": reshape,
        # Width and vertical stretch on the centre line do not depend on where the rig sits.
        "neck_profile": body_reshape.neck_profile(
            reshape, {"midline_x": 0., "head_y": 0., "neck_y": 0.}) if reshape else None,
        "hand_fit": hand_fit,
        "arm_joints": arm_joints,
        "drawn_points": str(drawn) if drawn else None,
        "drawn_points_sha256": sha256(drawn) if drawn else None,
        "body_fit": body_fit is True or (body_fit == "auto" and not why_not),
        "body_fit_required": body_fit is True,
        "body_fit_skipped": why_not if body_fit == "auto" else None,
        "hair_motion": motion,
        "face": face,
        "face_rig": ({**rig, "aliases_missing": (
                          {**FACE_RIG_NO_EQUIVALENT,
                           **({} if any(a in aliases for a in FACE_RIG_REST_ALIASES)
                              else {a: FACE_RIG_REST_BAKED for a in FACE_RIG_REST_ALIASES})} if aliases else {}),
                      "export_rest": ({c: 1.0 for c in rest_controls}
                                      if any(a in aliases for a in FACE_RIG_REST_ALIASES) else {}),
                      "depth_offset_cm": depth} if rig else None),
        "face_aliases": aliases,
        "face_states": list(FACE_STATES),
        "visemes": list(VISEMES),
        "head_weights": weights,
        "scatter_mask_m": [float(mask[0]), float(mask[1])],
        "skin_look": skin_look,
        "hair_look": hair_look,
        "teeth_look": teeth_look,
        "material_look": material_look,
        "two_sided_materials": two_sided,
        "closed_lids": lids,
        "mouth": mouth,
        "looks": looks,
        "height_cm": [float(height[0]), float(height[1])],
        "manny_refpose": str(refpose_path),
        "unreal": {**unreal, "dest": dest, "mesh": f"{dest}/SK_{name}_{version}"},
        "face_views": [list(v) for v in FACE_VIEWS],
        "body_views": [list(v) for v in BODY_VIEWS],
        "repo_root": str(Path(repo_root).resolve()),
        "output_directory": str(out),
        "paths": {
            "single": str(out / "01-single" / f"{name}_Single.glb"),
            "landmarks": str(out / "02-landmarks"),
            "rig": str(out / "02-rig"),
            "bound": str(out / "02-rig" / f"{name}_bound.blend"),
            "manny": str(out / "03-manny" / f"{name}_manny.blend"),
            "finish": str(out / "04-finish" / f"{name}_game.blend"),
            "facial": str(out / "04-finish" / f"{name}_facial.blend"),
            "coated": str(out / "04-finish" / f"{name}_coated.blend"),
            "fbx": str(out / "05-export" / f"{name}_{version}.fbx"),
            "textures": str(out / "05-export" / "textures"),
            "unreal": str(out / "06-unreal"),
            "surface": str(out / "04c-surface-check"),
            "bend": str(out / "04d-bend-check"),
            "closeups": str(out / "07-closeups"),
        },
        "character_tier": tier,
        "coat": coat,
        "notes": recipe.get("notes", ""),
    }
    return job


def _coat_profile(repo_root: Path) -> Any:
    """scripts/coat_profile.py, the coat block's one definition (Blender's Python reads it by path too)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("rac_coat_profile", Path(repo_root) / "scripts" / "coat_profile.py")
    if spec is None or spec.loader is None:
        raise GameReviewError("scripts/coat_profile.py is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def shape_owner_name(name: str, keys: list[str]) -> str:
    """A name for a mesh's shape keys (Blender's FBX export names the blend shape after the mesh data) that no key's
    name starts with. Unreal's FBX import strips the blend shape's name from the front of any channel that starts with
    it, ignoring case (a Maya convention): Ennix's mesh was named "Ennix", so "Ennix signature smirk" arrived as
    "signature smirk" and the game's face component never found its smirk (attempts 04-11, 2026-12-18/19)."""
    def clashes(candidate: str) -> bool:
        return any(key.lower().startswith(candidate.lower()) for key in keys)
    candidate, n = name, 0
    while clashes(candidate):
        n += 1
        candidate = f"{name}_shapes" + (str(n) if n > 1 else "")
    return candidate


def same_rig_inputs(job: dict[str, Any], earlier: dict[str, Any]) -> list[str]:
    """What differs between two jobs in anything steps 01-04 read (empty: the earlier game blend can be reused)."""
    keys = ("source_sha256", "skin_materials", "hair_materials", "rigid_head_materials", "bake_morphs", "bind", "hand_fit",
            "hair_motion", "closed_lids", "mouth",
            "head_weights", "scatter_mask_m", "manny_refpose", "reshape")
    differs = [key for key in keys if job.get(key) != earlier.get(key)]
    # a job from before the setting existed was rigged with the template elbow and wrist
    if job.get("arm_joints", ARM_JOINTS[0]) != earlier.get("arm_joints", ARM_JOINTS[0]):
        differs.append("arm_joints")
    if job.get("drawn_points_sha256") != earlier.get("drawn_points_sha256"):
        differs.append("drawn_points")
    if job.get("body_fit", False) != earlier.get("body_fit", False):
        differs.append("body_fit")
    # a finish from before the setting still has the ink across the mouth
    if job.get("clear_mouth_ink", False) != earlier.get("clear_mouth_ink", False):
        differs.append("clear_mouth_ink")
    return differs


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Resolve a game review recipe into its job file.")
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("resolve")
    one.add_argument("recipe", type=Path)
    one.add_argument("output_directory", type=Path)
    one.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    one.add_argument("--reuse-from", type=Path, help="an earlier attempt whose game blend may be reused")
    args = parser.parse_args(argv)
    try:
        job = resolve(args.recipe, args.output_directory, args.repo_root)
        if args.reuse_from:
            earlier = json.loads((args.reuse_from / "job.json").read_text(encoding="utf-8"))
            differs = same_rig_inputs(job, earlier)
            if differs:
                raise GameReviewError("cannot reuse " + str(args.reuse_from) + ": it differs in " + ", ".join(differs))
            job["reused_from"] = str(args.reuse_from.resolve())
    except GameReviewError as problem:
        print(f"RAC_ERROR {problem}", file=sys.stderr)
        return 2
    out = Path(job["output_directory"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    print("GAME_REVIEW_JOB", out / "job.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
