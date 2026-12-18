"""Only tiny, disposable reviews are enrolled here. The family silver stays upstairs."""

import json
import os

import pytest

from reference_asset_compiler import cli, retention as policy
from reference_asset_compiler.game_review import JOB_SCHEMA
from reference_asset_compiler.io import read_json, sha256_file, write_json

FRAME = "motion_HeroV1_Run_side_15"
RAW = f"07-closeups/{FRAME}.png"
RIG = "02-rig/Hero_Single_rigged.blend"
FINISH = "04-finish/Hero_game.blend"
SINGLE = "01-single/Hero_Single.glb"
SCRATCH = {RAW, RIG, SINGLE, "02-rig/Hero_Single_rigged.fbx", "02-rig/Hero_bound.blend",
           "03-manny/Hero_manny.blend"}


@pytest.fixture
def series(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / "scripts").mkdir()
    (root / "scripts/run_game_review.ps1").touch()
    (root / "source.glb").write_bytes(b"original")
    monkeypatch.setattr(policy, "WORK", root / "work")
    return root / "work/hero/game"


def make(series, n, *, name="Hero", project="Game", legacy=False, keep=False, reuse=False,
         source=None, motion=True):
    base = series / f"attempt{n:02d}"
    version = f"V{n}"
    source = source or policy.WORK.parent / "source.glb"
    fbx = f"05-export/{name}_{version}.fbx"
    files = SCRATCH | {FINISH, fbx, "05-export/color.png", "02-rig/gate-rig.json",
                       "02-rig/my_edit.blend", "07-closeups/closeups.jpg", "logs/report.log",
                       "07-closeups/face.png", "07-closeups/pose.png", "07-closeups/motion_extra.png",
                       f"07-closeups/baseline/{FRAME}.png", "07-closeups/compare.jpg"}
    if motion:
        files.add("07-closeups/motion.jpg")
    for key in files:
        p = base / key.replace("Hero", name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(key.encode())
    shots = base / "07-closeups"
    write_json(shots / "done.json", {"shots": [FRAME, "../source", "face", "motion_extra"]})
    job = {"schema": JOB_SCHEMA, "name": name, "version": version, "source": str(source),
           "source_sha256": sha256_file(source), "unreal": {"project": project},
           "repo_root": str(policy.WORK.parent), "output_directory": str(base)}
    write_json(base / "job.json", job)
    steps = {s: {"exit_code": 0} for s in ("00-job", "05-export", "06-unreal", "07-sheet")}
    if reuse:
        steps["01-04"] = {"reused_from": "earlier"}
    receipt = {
        "schema": policy.REVIEW, "review_only": True, "production_ready": False, "name": name,
        "version": version, "source_sha256": job["source_sha256"], "source": str(source),
        "job": str(base / "job.json"), "steps": steps, "finished_utc": f"2026-11-{n:02d}T12:00:00Z",
        "finish_sha256": sha256_file(base / FINISH.replace("Hero", name)),
        "fbx_sha256": sha256_file(base / fbx),
        "closeups": {p.name: sha256_file(p) for p in shots.iterdir() if p.suffix in (".png", ".jpg")},
    }
    if not legacy:
        receipt.update(scratch_policy=policy.SCHEMA, keep_full_review=keep)
    write_json(base / "game-review.json", receipt)
    return base


def contents(path):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def test_third_success_retires_only_expected_scratch(series):
    a, b, c = [make(series, i) for i in range(1, 4)]
    policy.complete(a)
    original = contents(a)
    assert policy.complete(b)["removed_bytes"] == 0
    assert contents(a) == original
    assert policy.complete(c)["removed_bytes"] == sum(len(original[k]) for k in SCRATCH)
    retained = contents(a)
    assert original.keys() - retained.keys() == SCRATCH
    assert retained.keys() - original.keys() == {policy.RETIRED}
    assert all(original[k] == retained[k] for k in original.keys() & retained.keys())
    receipt = read_json(a / policy.RETIRED)
    assert receipt["complete"] and set(receipt["removed"]) == SCRATCH
    assert all((p / k).exists() for p in (b, c) for k in SCRATCH)
    assert policy.complete(make(series, 4))["removed_bytes"] > 0
    assert contents(a) == retained


def test_preview_is_read_only_and_legacy_never_enrolls(series, capsys):
    old = [make(series, i, legacy=True) for i in range(1, 4)]
    (series / "attempt04").mkdir()
    (series / "attempt04/job.json").write_text("{")
    before = contents(series)
    assert cli.main(["retention", str(series)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["dry_run"] and report["completed"] == 3 and report["unrecognized_or_partial"] == 1
    assert report["older_scratch_bytes_before_checks"] == {"legacy": sum(map(len, SCRATCH)), "managed": 0}
    with pytest.raises(ValueError):
        policy.complete(old[0])
    assert contents(series) == before
    for i in (5, 6):
        policy.complete(make(series, i))
    result = policy.complete(make(series, 7))
    assert result["removed_bytes"] == 0 and "attempt04" in result["skipped"][0]
    (series / "attempt04/job.json").unlink()
    assert policy.complete(make(series, 8))["removed_bytes"] > 0
    assert all((p / RIG).is_file() and not (p / policy.MANIFEST).exists() for p in old)


@pytest.mark.parametrize("pin", ["flag", ".rac-keep", "state.json", "02-rig/state.json",
                                 "07-closeups/.rac-keep", "source"])
def test_pinned_reviews_survive(series, pin):
    a = make(series, 1, keep=pin == "flag")
    policy.complete(a)
    if pin not in ("flag", "source"):
        (a / pin).touch()
    before = contents(a)
    policy.complete(make(series, 2, source=a / SINGLE if pin == "source" else None))
    policy.complete(make(series, 3))
    assert contents(a) == before


@pytest.mark.parametrize("change", [RIG, RAW, FINISH, "05-export/Hero_V1.fbx",
                                   "07-closeups/motion.jpg", "game-review.json", policy.MANIFEST])
def test_drift_or_redirect_holds_entire_attempt(series, change):
    a = make(series, 1)
    policy.complete(a)
    if change == policy.MANIFEST:
        data = read_json(a / change)
        data["files"]["../other/model.glb"] = data["files"][SINGLE]
        write_json(a / change, data)
    else:
        with (a / change).open("ab") as stream:
            stream.write(b" ")
    policy.complete(make(series, 2))
    before = contents(a)
    result = policy.complete(make(series, 3))
    assert result["removed_bytes"] == 0 and result["skipped"]
    assert contents(a) == before


def test_partial_or_broken_rollback_cannot_rotate(series):
    a, b, c = [make(series, i) for i in range(1, 4)]
    policy.complete(a)
    policy.complete(b)
    (b / FINISH).unlink()
    with pytest.raises(ValueError, match="review output"):
        policy.complete(c)
    assert (a / RIG).exists() and not (series / ".rac-retention.lock").exists()
    partial = make(series, 4)
    record = read_json(partial / "game-review.json")
    record["steps"]["06-unreal"]["exit_code"] = 1
    write_json(partial / "game-review.json", record)
    with pytest.raises(ValueError, match="completed"):
        policy.complete(partial)
    assert (a / RIG).exists() and not (partial / policy.MANIFEST).exists()


def test_separate_character_project_and_series(series):
    a = make(series, 1)
    policy.complete(a)
    for i in (2, 3):
        policy.complete(make(series, i, project="Other"))
        policy.complete(make(series, i + 2, name="Other"))
        policy.complete(make(series.parent / "other", i))
    assert (a / RIG).exists()


def test_links_reuse_and_missing_motion_sheet(series):
    a, b = make(series, 1, reuse=True), make(series, 2, motion=False)
    policy.complete(a)
    os.link(b / RIG, series / "hand_edit.blend")
    policy.complete(b)
    policy.complete(make(series, 3))
    policy.complete(make(series, 4))
    assert (a / RIG).exists() and not (a / RAW).exists()
    assert (b / RIG).exists() and (b / RAW).exists() and not (b / SINGLE).exists()
    assert (series / "hand_edit.blend").read_bytes() == RIG.encode()


def test_checkout_boundary_lock_and_parent_pin(series):
    outside = make(policy.WORK.parent / "elsewhere", 1)
    with pytest.raises(ValueError, match="checkout"):
        policy.complete(outside)
    current = make(series, 1)
    lock = series / ".rac-retention.lock"
    lock.touch()
    with pytest.raises(FileExistsError):
        policy.complete(current)
    assert lock.exists()
    lock.unlink()
    (series / ".rac-keep").touch()
    assert policy.complete(current)["held"]
    assert not (current / policy.MANIFEST).exists()
