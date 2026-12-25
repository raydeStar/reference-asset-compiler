"""The runner that shares the suite out over several pytest runs: nothing may be lost, and no failure hidden."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_tests  # noqa: E402


def suite(tmp_path, monkeypatch, **files):
    (tmp_path / "tests").mkdir()
    for name, body in files.items():
        (tmp_path / "tests" / f"test_{name}.py").write_text(body)
    monkeypatch.setattr(run_tests, "ROOT", tmp_path)


def test_every_file_is_in_exactly_one_handful(tmp_path):
    files = []
    for i in range(23):
        files.append(tmp_path / f"test_{i}.py")
        files[-1].write_text("x" * i)
    for workers in (1, 3, 8, 40):
        got = run_tests.handfuls(files, workers)
        assert sorted(f for some in got for f in some) == sorted(files) and all(got)


def test_the_last_line_of_pytest_is_counted():
    assert run_tests.counts("x\n12 passed, 3 skipped, 1 warning in 2.10s\n") == {"passed": 12, "skipped": 3, "warning": 1}
    assert run_tests.counts("==== 1 failed, 2 passed in 65.02s (0:01:05) ====") == {"failed": 1, "passed": 2}
    assert run_tests.counts("Traceback") == {}


def test_one_failure_among_many_runs_fails_the_whole_and_is_shown(tmp_path, monkeypatch, capsys):
    good = "def test_a():\n    pass\n"
    skipped = "import pytest\npytest.skip('no card', allow_module_level=True)\n"
    suite(tmp_path, monkeypatch, one=good, two=good, three=skipped)
    assert run_tests.main(["--workers", "2"]) == 0
    assert "2 passed" in capsys.readouterr().out
    assert run_tests.main(["--workers", "2", "-qq"]) == 0          # too quiet for a count is not a failure
    assert "all passed" in capsys.readouterr().out
    (tmp_path / "tests/test_four.py").write_text("def test_b():\n    assert 'the reason' == ''\n")
    assert run_tests.main(["--workers", "2"]) == 1
    assert "the reason" in capsys.readouterr().out


@pytest.mark.parametrize("body", ["import nothing_of_that_name\n", "import os\nos._exit(3)\n"])
def test_a_file_that_cannot_be_read_or_a_crash_is_a_failure(tmp_path, monkeypatch, body):
    suite(tmp_path, monkeypatch, fine="def test_a():\n    pass\n", broken=body)
    assert run_tests.main(["--workers", "2"]) == 1
