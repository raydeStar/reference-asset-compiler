"""Bound game-review scratch without treating an ignored directory as disposable."""

from __future__ import annotations

import os
import re
import stat
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .game_review import JOB_SCHEMA
from .io import read_json, sha256_file, write_retained_json

WINDOW = 2
WORK = Path(__file__).resolve().parents[2] / "work"
MANIFEST = "review-scratch.json"
RETIRED = "review-retired.json"
SCHEMA = "reference-asset-compiler.review-scratch.v1"
REVIEW = "reference-asset-compiler.game-review.v1"
ATTEMPT = re.compile(r"attempt[0-9]+")
MOTION = re.compile(r"motion_[A-Za-z0-9_]+_(?:side|three_quarter)_[0-9]{2}\.png")
REQUIRED = ("00-job", "05-export", "06-unreal", "07-sheet")
INVALID = (KeyError, TypeError, ValueError, OSError, AttributeError)


def _plain(path: Path, *, directory: bool = False) -> bool:
    """lstat catches junctions on Python 3.11 too. The butler never takes a shortcut."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return (stat.S_ISDIR(info.st_mode) if directory
            else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def _safe_directory(path: Path) -> bool:
    return all(_plain(p, directory=True) for p in (path, *path.parents))


def _held(path: Path) -> bool:
    return any(os.path.lexists(p / flag) for p in (path, *path.parents)
               for flag in (".rac-keep", "state.json"))


def _contains_ledger(path: Path) -> bool:
    """A ledger nested inside a review also rules out rotation. Never cross a link."""
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.name.lower() in ("state.json", ".rac-keep"):
                return True
            if entry.is_dir(follow_symlinks=False):
                child = Path(entry.path)
                if not _plain(child, directory=True) or _contains_ledger(child):
                    return True
    return False


@dataclass
class Review:
    path: Path
    finished: datetime
    group: tuple[str, str]
    receipt: dict
    job: dict

    def managed(self) -> bool:
        return (self.receipt.get("scratch_policy") == SCHEMA
                and Path(self.job["repo_root"]) == WORK.parent
                and self.path.is_relative_to(WORK) and _plain(self.path / MANIFEST))

    def protected(self) -> bool:
        return (self.receipt.get("keep_full_review") is True or _held(self.path)
                or os.path.lexists(self.path / RETIRED) or _contains_ledger(self.path))


def _read(path: Path) -> Review | None:
    if not (ATTEMPT.fullmatch(path.name) and _safe_directory(path)
            and _plain(path / "job.json") and _plain(path / "game-review.json")):
        return None
    job = read_json(path / "job.json")
    receipt = read_json(path / "game-review.json")
    name = job["name"]
    version = job["version"]
    if not (job["schema"] == JOB_SCHEMA and receipt["schema"] == REVIEW
            and receipt.get("review_only") is True and receipt.get("production_ready") is False
            and receipt.get("finished_utc")
            and all(receipt["steps"][s]["exit_code"] == 0 for s in REQUIRED)
            and isinstance(receipt.get("keep_full_review", False), bool)
            and isinstance(receipt["closeups"], dict)
            and receipt["name"] == name and re.fullmatch(r"[A-Z][A-Za-z0-9]{1,31}", name)
            and receipt["version"] == version and re.fullmatch(r"V[0-9]{1,3}", version)
            and Path(job["output_directory"]) == path and Path(receipt["job"]) == path / "job.json"
            and job["source_sha256"] == receipt["source_sha256"]
            and Path(job["source"]) == Path(receipt["source"])
            and Path(job["repo_root"]).is_absolute()):
        return None
    finished = datetime.fromisoformat(receipt["finished_utc"])
    if not finished.tzinfo:
        return None
    return Review(path, finished, (name, os.path.normcase(job["unreal"]["project"])), receipt, job)


def _scratch(review: Review) -> list[Path]:
    """Derive every name locally. Never accept deletion paths from a receipt."""
    base, name = review.path, review.group[0]
    paths = []
    if "01-04" not in review.receipt["steps"]:
        paths = [base / "01-single" / f"{name}_Single.glb",
                 base / "02-rig" / f"{name}_Single_rigged.blend",
                 base / "02-rig" / f"{name}_Single_rigged.fbx",
                 base / "02-rig" / f"{name}_bound.blend",
                 base / "03-manny" / f"{name}_manny.blend"]
    shots = base / "07-closeups"
    recorded = review.receipt["closeups"]
    if (_plain(shots, directory=True) and _plain(shots / "motion.jpg")
            and _plain(shots / "done.json") and "motion.jpg" in recorded):
        # Pose, face, body and hand views remain available to -Compare.
        for stem in read_json(shots / "done.json")["shots"]:
            filename = f"{stem}.png"
            if MOTION.fullmatch(filename) and filename in recorded:
                paths.append(shots / filename)
    return sorted({p for p in paths if _plain(p.parent, directory=True) and _plain(p)})


def _snapshot(review: Review) -> dict:
    """Recompute on retirement. Any edits, missing outputs or new links stop the sweep."""
    base, receipt, job = review.path, review.receipt, review.job
    name, version = job["name"], job["version"]
    required = {
        base / "04-finish" / f"{name}_game.blend": receipt["finish_sha256"],
        base / "05-export" / f"{name}_{version}.fbx": receipt["fbx_sha256"],
        base / "07-closeups" / "closeups.jpg": receipt["closeups"]["closeups.jpg"],
    }
    for p, expected in required.items():
        if not _plain(p.parent, directory=True) or not _plain(p) or sha256_file(p) != expected:
            raise ValueError(f"missing or changed review output: {p.name}")
    source = Path(job["source"])
    if (not source.is_absolute() or source.suffix.lower() != ".glb" or not source.is_file()
            or sha256_file(source) != job["source_sha256"]):
        raise ValueError("source changed")
    files = {}
    for p in _scratch(review):
        if p.samefile(source):
            raise ValueError("source used as scratch")
        digest = sha256_file(p)
        if p.suffix == ".png" and digest != receipt["closeups"][p.name]:
            raise ValueError("motion frame changed")
        files[p.relative_to(base).as_posix()] = [p.stat().st_size, digest]
    proof = {key: sha256_file(base / key) for key in ("job.json", "game-review.json")}
    if any(key.endswith(".png") for key in files):
        shots = base / "07-closeups"
        if sha256_file(shots / "motion.jpg") != receipt["closeups"]["motion.jpg"]:
            raise ValueError("motion sheet changed")
        proof["07-closeups/done.json"] = sha256_file(shots / "done.json")
    return {"schema": SCHEMA, "proof": proof, "files": files}


def _reviews(series: Path) -> tuple[list[Review], int]:
    valid, skipped = [], 0
    for child in series.iterdir():
        if not ATTEMPT.fullmatch(child.name):
            continue
        try:
            candidate = _read(child)
        except INVALID:
            candidate = None
        if candidate:
            valid.append(candidate)
        else:
            skipped += 1
    return sorted(valid, key=lambda r: (r.finished, r.path.name), reverse=True), skipped


def preview(series: Path) -> dict:
    """Read-only counterfactual, including pre-policy attempts for sizing only."""
    series = series.absolute()
    if not _safe_directory(series):
        raise ValueError("provide an existing, unlinked review series directory")
    reviews, skipped = _reviews(series)
    counts = {}
    sizes = {"managed": 0, "legacy": 0}
    protected = []
    for review in reviews:
        category = "managed" if review.managed() else "legacy"
        group = (review.group, category)
        counts[group] = counts.get(group, 0) + 1
        path = review.path
        if review.protected() or counts[group] <= WINDOW:
            protected.append(path.name)
            continue
        sizes[category] += sum(p.stat().st_size for p in _scratch(review))
    return {"dry_run": True, "series": str(series), "keep_latest": WINDOW,
            "completed": len(reviews), "unrecognized_or_partial": skipped,
            "protected_or_retired": protected, "older_scratch_bytes_before_checks": sizes,
            "legacy_automatic_removal": False}


def _verify(review: Review) -> dict:
    """Check the original records before following even a source reference."""
    path = review.path
    if not review.managed() or not _safe_directory(path) or os.path.lexists(path / RETIRED):
        raise ValueError("not an intact managed review")
    manifest = read_json(path / MANIFEST)
    for key in ("job.json", "game-review.json"):
        if not _plain(path / key) or sha256_file(path / key) != manifest["proof"][key]:
            raise ValueError(f"{key} changed since completion")
    if _snapshot(review) != manifest:
        raise ValueError("scratch or review changed since completion")
    return manifest


def _retire(review: Review) -> int:
    """Remove individually verified scratch only. Never follow a path supplied by a manifest."""
    path = review.path
    manifest = _verify(review)
    files = _scratch(review)
    if review.protected() or not files:
        return 0
    # The immutable manifest is the before-image. Record even a partial sweep on a lock error.
    removed = []
    try:
        for file in files:
            key = file.relative_to(path).as_posix()
            if (not _safe_directory(file.parent) or not _plain(file) or _held(file.parent)
                    or sha256_file(file) != manifest["files"][key][1]):
                raise ValueError("scratch changed during retirement")
            file.unlink()
            removed.append(key)
    finally:
        write_retained_json(path / RETIRED, {
            "schema": "reference-asset-compiler.review-retired.v1",
            "manifest_sha256": sha256_file(path / MANIFEST), "removed": removed,
            "complete": len(removed) == len(files),
        })
    return sum(manifest["files"][key][0] for key in removed)


def complete(attempt: Path) -> dict:
    """Private post-success hook. Only the runner enrolls a new, empty-at-start attempt."""
    attempt = attempt.absolute()
    if (not (WORK.parent / "scripts" / "run_game_review.ps1").is_file()
            or not attempt.is_relative_to(WORK) or attempt.resolve() != attempt
            or not _safe_directory(attempt) or not ATTEMPT.fullmatch(attempt.name)):
        raise ValueError("rotation requires work/.../attemptNN in this checkout")
    current = _read(attempt)
    if current is None or current.receipt.get("scratch_policy") != SCHEMA:
        raise ValueError("no completed, managed review")
    if Path(current.job["repo_root"]) != WORK.parent:
        raise ValueError("review belongs to another checkout")
    if _held(attempt) or _contains_ledger(attempt):
        return {"removed_bytes": 0, "held": True}
    series = attempt.parent
    lock = series / ".rac-retention.lock"
    with lock.open("x"):
        pass
    try:
        if os.path.lexists(attempt / MANIFEST) or os.path.lexists(attempt / RETIRED):
            raise ValueError("attempt already registered")
        write_retained_json(attempt / MANIFEST, _snapshot(current))
        reviews, _ = _reviews(series)
        managed = [r for r in reviews if r.group == current.group and r.managed()]
        if len(managed) <= WINDOW or managed[0].path != attempt:
            return {"removed_bytes": 0, "held": True}
        # The new review was just checked. A broken rollback cannot displace a healthy one.
        for previous in managed[1:WINDOW]:
            _verify(previous)
        # An attempt can itself supply a later model. Treat that as a pin.
        sources = set()
        for directory in series.iterdir():
            if ATTEMPT.fullmatch(directory.name) and _plain(directory, directory=True):
                job = directory / "job.json"
                if os.path.lexists(job):
                    try:
                        if not _plain(job):
                            raise ValueError("linked job")
                        source = Path(read_json(job)["source"])
                        if not source.is_absolute():
                            raise ValueError("relative source")
                        sources.update(source.resolve().parents)
                    except INVALID:
                        reason = f"{directory.name}: could not check source dependencies"
                        return {"removed_bytes": 0, "skipped": [reason]}
        removed = 0
        skipped = []
        for review in managed[WINDOW:]:
            if review.path in sources or review.protected():
                continue
            try:
                removed += _retire(review)
            except INVALID as error:
                skipped.append(f"{review.path.name}: {error}")
        return {"removed_bytes": removed, "skipped": skipped}
    finally:
        lock.unlink()


if __name__ == "__main__":
    try:
        result = complete(Path(sys.argv[1]))
        print(f"[retention] {result['removed_bytes']:,} scratch bytes retired. The portraits stay.")
        for note in result.get("skipped", []):
            print(f"[retention] skipped {note}")
    except INVALID as error:
        print(f"[retention] skipped: {error}. The review stands.", file=sys.stderr)
        sys.exit(1)
