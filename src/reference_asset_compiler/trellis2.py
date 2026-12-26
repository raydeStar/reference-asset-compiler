"""Where TRELLIS.2 runs: its checkout and Python inside a Linux environment (WSL on Windows).

- RAC_TRELLIS2_ROOT: the TRELLIS.2 checkout, as a Linux path (default ~/ai/TRELLIS.2)
- RAC_TRELLIS2_PYTHON: the Python of its environment (default ~/ai/envs/trellis2-turbo/bin/python)
- RAC_TRELLIS2_EXPORTER: Voyager's exporter, for painted models only (default ~/ai/trellis2-turbo/exporter)
- RAC_WSL_DISTRO: the WSL distribution that holds them (Windows only)

docs/TRELLIS2.md says how to set them up.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from .pixal import DEFAULT_DISTRO, linux_path

RUNNER = Path(__file__).resolve().parents[2] / "workflows" / "geometry" / "trellis2" / "run_trellis2.py"
DEFAULT_GENERATOR = "hunyuan"                           # what scans a drawn character whose file does not say


def generator(spec: dict) -> str:
    """What makes the shape of a drawn character: "trellis2" or "hunyuan"."""
    g = spec.get("generator", DEFAULT_GENERATOR)
    if g not in ("trellis2", "hunyuan"):
        raise SystemExit('generator: "{0}" is not trellis2 or hunyuan'.format(g))
    return g


NOT_HERE = ('TRELLIS.2 is not set up here: see docs/TRELLIS2.md, or take "generator": "trellis2" out of '
            "the character file to scan with Hunyuan3D")


def ready() -> bool:
    """Whether TRELLIS.2 and its Python are where they should be. Takes a second; nothing is loaded."""
    try:
        return subprocess.run(command(None), stdin=subprocess.DEVNULL, capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):        # no WSL at all
        return False


def command(request: Path | None, on_windows: bool | None = None) -> list[str]:
    """The call that carries out `request`; without one, the call that only looks whether everything is there."""
    on_windows = sys.platform == "win32" if on_windows is None else on_windows
    quote = lambda s: "'" + str(s).replace("'", "'\\''") + "'"  # noqa: E731
    where = {}
    for name, default in (("ROOT", "TRELLIS.2"), ("PYTHON", "envs/trellis2-turbo/bin/python"), ("EXPORTER", "trellis2-turbo/exporter")):
        given = os.environ.get("RAC_TRELLIS2_" + name)
        where[name] = quote(given) if given else '"$HOME/ai/{0}"'.format(default)
    keep = "".join("export {0}={1}; ".format(k, quote(os.environ[k])) for k in ("RAC_MIN_FREE_VRAM_MIB", "RAC_GPU_LOCK_PATH", "RAC_TRELLIS2_KEEP_RAW") if os.environ.get(k))
    script = (
        "{keep}export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. RAC_TRELLIS2_EXPORTER={EXPORTER}; "
        # without this Warp finds no graphics card under WSL
        "[ -d /usr/lib/wsl/lib ] && export LD_LIBRARY_PATH=/usr/lib/wsl/lib:$LD_LIBRARY_PATH; "
        "cd {ROOT} && [ -x {PYTHON} ] || {{ echo {lost}; exit 3; }}; "
        "{do}"
    ).format(keep=keep, lost=quote(NOT_HERE), do="exit 0" if request is None else
             "exec {0} {1} {2}".format(where["PYTHON"], quote(linux_path(RUNNER)), quote(linux_path(request))), **where)
    if on_windows:
        return ["wsl.exe", "-d", os.environ.get("RAC_WSL_DISTRO") or DEFAULT_DISTRO, "--", "bash", "-c", script]
    return ["bash", "-c", script]


def run(jobs: list[dict], folder: Path) -> None:
    """All the jobs in one go. Each writes its own folder and generation.json; stops with a plain reason if one failed."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    request, log = folder / "request.json", folder / "run.log"
    told = [{**j, "picture": linux_path(j["picture"]), "output": linux_path(j["output"])} for j in jobs]
    request.write_text(json.dumps({"jobs": told}, indent=1), encoding="utf-8")
    with open(log, "w", encoding="utf-8") as out:
        code = subprocess.call(command(request), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    if not code:
        return
    why = []
    for j in jobs:
        note = Path(j["output"]) / "generation.json"
        if note.is_file():
            note = json.loads(note.read_text(encoding="utf-8"))
            if not note["ok"]:
                why.append("{0} {1}: {2}".format(j["kind"], j["seed"], note["error"]))
    if not why:
        lines = [x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        why = lines[-1:]
    raise SystemExit("TRELLIS.2 did not finish (exit {0}): {1}; see {2}".format(code, "; ".join(why), log))
