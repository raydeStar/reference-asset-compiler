"""The whole test suite, its files shared out over several pytest runs at once.

  python scripts/run_tests.py [--workers N] [pytest arguments]

Each run takes a handful of files and then the next handful, so one slow file does not hold up the rest. A run that finds
no test at all in its files (every one skipped at import) is not a failure. What failed is printed in full; exit 0 only when
every run passed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
NO_TESTS = 5                                        # pytest's exit code for it


def handfuls(files, workers):
    """The files, largest first, dealt out in four handfuls for every worker."""
    files = sorted(files, key=lambda f: (-f.stat().st_size, f.name))
    n = max(1, min(len(files), workers * 4)) if workers > 1 else 1
    return [files[i::n] for i in range(n)]


def counts(output):
    """{'passed': 12, 'skipped': 3} from pytest's last line."""
    last = next((x for x in reversed(output.splitlines()) if re.search(r"\d+ \w+.* in [\d.]+s", x)), "")
    return {k.rstrip("s") if k == "errors" else k: int(n) for n, k in re.findall(r"(\d+) ([a-z]+)", last.split(" in ")[0])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    args, extra = parser.parse_known_args(argv)
    files = list((ROOT / "tests").glob("test_*.py"))
    # Several runs at once must not each start a thread for every core.
    env = {**os.environ}
    if args.workers > 1:
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
            env.setdefault(name, str(max(1, min(4, (os.cpu_count() or 1) // args.workers))))

    def run(some):
        done = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *extra, *map(str, some)], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout

    start, total, bad, good = time.time(), {}, 0, 0
    with ThreadPoolExecutor(args.workers) as pool:
        for code, output in pool.map(run, handfuls(files, args.workers)):
            for k, n in counts(output).items():
                total[k] = total.get(k, 0) + n
            good += code == 0
            if code not in (0, NO_TESTS):
                bad += 1
                print(output, flush=True)
    print(", ".join(f"{n} {k}" for k, n in sorted(total.items())) or ("all passed" if good and not bad else "no counts" if bad else "no tests ran"), f"in {time.time() - start:.0f}s, {args.workers} at a time")
    return 1 if bad or not good else 0


if __name__ == "__main__":
    raise SystemExit(main())
