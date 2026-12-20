"""The game review's close-up schedule (scripts/ue5/closeup_schedule.py, run by game_review_play.py): frames and
written shots, not the wall clock, move it on. The clock-driven schedule skipped Ennix attempt23's default-look
three-quarter shot and caught his new hair material grey when the game stalled (2026-12-19)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cs():
    spec = importlib.util.spec_from_file_location("closeup_schedule", ROOT / "scripts" / "ue5" / "closeup_schedule.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(cs, steps, write_after, hold=5):
    """Drive the schedule frame by frame: each step's shot lands on disk write_after[i] frames after it is taken."""
    state, shots, frames = {"step": 0}, [], 0
    taken_at = None
    while state["step"] < steps:
        frames += 1
        assert frames < 10_000
        i = state["step"]
        written = taken_at is not None and frames - taken_at >= write_after[i]
        action = cs.shot_step(state, hold, written)
        if action == "shoot":
            shots.append(i)
            taken_at = frames
        elif action == "next":
            state["step"] = i + 1
            taken_at = None
    return shots


def test_every_step_is_shot_once_in_order_however_slowly_its_shot_is_written(cs):
    assert run(cs, 4, [1, 1, 1, 1]) == [0, 1, 2, 3]
    assert run(cs, 4, [1, 300, 2, 1]) == [0, 1, 2, 3]     # a shot that takes 300 frames to land holds the next step


def test_the_shot_waits_for_its_view_to_render(cs):
    state = {"step": 0}
    actions = [cs.shot_step(state, 5, False) for _ in range(5)]
    assert actions == ["wait"] * 4 + ["shoot"]              # the view set on frame 1 renders four frames first


def test_a_shot_already_on_disk_does_not_skip_the_hold(cs):
    state = {"step": 0}
    assert [cs.shot_step(state, 5, True) for _ in range(6)] == ["wait"] * 4 + ["shoot", "next"]


def test_a_shot_that_never_lands_is_an_error_not_a_skipped_step(cs):
    state = {"step": 2}
    with pytest.raises(RuntimeError, match="close-up step 2"):
        for _ in range(5 + cs.SHOT_WAIT_FRAMES + 2):
            cs.shot_step(state, 5, False)
