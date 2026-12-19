"""The face problems the review sheet prints above its pictures."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("game_review_sheet", ROOT / "scripts" / "game_review_sheet.py")
sheet = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sheet)

STATES = ["rest", "idle", "combat", "hurt", "climb", "hang", "glide", "blink"]


def _done(targets, **face):
    return {"face_pass": {"states": STATES, "targets": targets, **face}}


def test_expressions_that_drive_nothing_of_their_own_are_a_problem():
    # attempt07 of Ennix: a Blueprint tuned for a three-morph head; every state but idle was empty
    smirk = {"Ennix signature smirk": 0.2}
    targets = {"rest": {}, "idle": smirk, "combat": {}, "hurt": {}, "climb": {}, "hang": dict(smirk),
               "glide": {"mouth-corner-puller": 0.3}, "blink": {**smirk, "Blink": 1.0}}

    problems = sheet.face_problems(_done(targets))

    assert len(problems) == 1
    assert problems[0].endswith(": combat, hurt, climb, hang")


def test_expressions_the_review_filled_from_the_components_defaults_are_named_for_the_install():
    distinct = {s: {"m": i / 10} for i, s in enumerate(STATES)}
    distinct["rest"] = {}
    filled = {"combat": {"weights": {"eyebrows-left-down": 0.5}, "dropped": ["nose-left-dilatation"]}}

    problems = sheet.face_problems(_done(distinct, expressions_from_defaults=filled))

    assert problems == [problems[0]] and "installing this head must set: combat" in problems[0]


def test_a_face_whose_states_all_differ_has_no_problem():
    distinct = {s: {"m": i / 10} for i, s in enumerate(STATES)}
    distinct["rest"] = {}

    assert sheet.face_problems(_done(distinct)) == []
