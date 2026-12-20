"""Inspect the running blend grid. Sample raw native poses before the post-process graph."""

import json
import os
from pathlib import Path
import unreal

dest = Path(os.environ["RAC_UPPER_OUT"])
job = json.loads(Path(os.environ["RAC_UPPER_BASE"], "job.json").read_text())
space = unreal.load_asset(job["unreal"]["review_speed_blend"])
options = unreal.AnimPoseEvaluationOptions()
options.optional_skeletal_mesh = unreal.load_asset(job["unreal"]["mesh"])
options.evaluation_type = unreal.AnimDataEvalType.RAW
names = json.loads(Path(os.environ["RAC_NATIVE_RIG"]).read_text())["bones"]
grid = []
anims = {}
for row in space.get_editor_property("sample_data"):
    seq = row.get_editor_property("animation")
    v = row.get_editor_property("sample_value")
    tag = seq.get_path_name()
    grid.append(dict(asset=tag, x=v.x, y=v.y, rate=row.get_editor_property("rate_scale")))
    if tag in anims:
        continue
    fps = seq.get_editor_property("platform_target_frame_rate").get_editor_property("default")
    hz = round(fps.numerator / fps.denominator)
    length = seq.get_play_length()
    frames = round(hz * length) + 1
    if hz not in (30, 60) or frames > 301:
        raise ValueError((tag, hz, frames))
    clip = anims[tag] = dict(fps=hz, frames=frames, length=length, tracks={n: [] for n in names})
    for f in range(frames):
        pose = unreal.AnimPoseExtensions.get_anim_pose_at_time(seq, min(length, f / hz), options)
        for n in names:
            transform = unreal.AnimPoseExtensions.get_bone_pose(
                pose, n, unreal.AnimPoseSpaces.LOCAL
            )
            t, q = transform.translation, transform.rotation
            clip["tracks"][n].append([t.x, t.y, t.z, q.x, q.y, q.z, q.w])
(dest / "raw.json").write_text(json.dumps(dict(grid=grid, clips=anims, bones=names)))
unreal.log("Shoulder inspection complete. The cuffs have given their testimony.")
