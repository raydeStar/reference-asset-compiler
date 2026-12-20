"""The close-up schedule for game_review_play.py, kept apart from Unreal so tests can run it.

Close-ups count rendered frames, not seconds: each view holds STEP_FRAMES before its shot, and the next step starts
once the shot is on disk. The wall-clock schedule this replaces shot in each 2 s step's last half second, so a stall
through that half second skipped the step: Ennix attempt23's first default-look shot caught his new hair material
still grey and its three-quarter shot never came (2026-12-19, with another game rendering on the GPU)."""

STEP_FRAMES = 90             # 1.5 s at 60 fps, where the old schedule shot
MOTION_STEP_FRAMES = 42      # 0.7 s at 60 fps, where the old 1.2 s motion steps shot
SHOT_WAIT_FRAMES = 600       # a shot not on disk by then is an error, never a silently skipped step


def shot_step(state, hold, written):
    """One rendered frame of a close-up step: 'shoot' on its hold-th frame, 'next' once the shot is written, else
    'wait'. Frames, not seconds, so a stall cannot skip a step or shoot before the view has rendered; a shot not
    written within SHOT_WAIT_FRAMES raises instead of being skipped."""
    state['frames'] = state.get('frames', 0) + 1
    if state['frames'] == hold:
        return 'shoot'
    if state['frames'] > hold and written:
        state['frames'] = 0
        return 'next'
    if state['frames'] > hold + SHOT_WAIT_FRAMES:
        raise RuntimeError(f'close-up step {state.get("step", 0)}: no shot on disk {SHOT_WAIT_FRAMES} frames after it '
                           'was taken')
    return 'wait'
