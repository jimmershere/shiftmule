"""bin/shiftmule, the source-tree launcher, must find a usable interpreter.

On RHEL-family systems (Oracle Linux included) ``python3`` is the platform
interpreter — 3.6 on release 8, 3.9 on release 9 — and Python 3.12 is installed
beside it as ``python3.12``, usually without PyYAML. These tests fake that
arrangement with small wrappers on a private PATH.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[1] / "bin" / "shiftmule"


def _wrapper(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _run(bindir: Path, **env: str) -> subprocess.CompletedProcess:
    full = {"PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(bindir), **env}
    return subprocess.run(["bash", str(LAUNCHER), "--version"], capture_output=True, text=True, env=full)


def _too_old(path: Path) -> None:
    # Stands in for the platform interpreter: any version check fails, and if it
    # were ever used to run the CLI the marker would show up in the output.
    _wrapper(path, 'case "$1" in -c) exit 1 ;; esac\necho RAN-THE-OLD-PYTHON\nexit 0\n')


def test_launcher_skips_an_old_python3_and_uses_python312(tmp_path: Path) -> None:
    _too_old(tmp_path / "python3")
    _wrapper(tmp_path / "python3.14", "exit 127\n")
    _wrapper(tmp_path / "python3.13", "exit 127\n")
    _wrapper(tmp_path / "python3.12", 'exec %s "$@"\n' % sys.executable)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("shiftmule ") and "RAN-THE-OLD-PYTHON" not in result.stdout


def test_launcher_uses_the_vendored_pyyaml_when_the_interpreter_has_none(tmp_path: Path) -> None:
    # -S: no site-packages, so `import yaml` fails the way it does on a fresh python3.12.
    _wrapper(tmp_path / "python3", 'exec %s -S "$@"\n' % sys.executable)
    probe = subprocess.run([str(tmp_path / "python3"), "-c", "import yaml"], capture_output=True)
    assert probe.returncode != 0, "this interpreter finds PyYAML even without site-packages; the test proves nothing here"
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("shiftmule ")


def test_launcher_says_what_to_install_when_nothing_is_new_enough(tmp_path: Path) -> None:
    for name in ("python3", "python3.14", "python3.13", "python3.12"):
        _too_old(tmp_path / name)
    result = _run(tmp_path, SHIFTMULE_PYTHON="")
    if result.returncode == 0:
        # The repo's own .venv is the last resort and exists on a developer machine.
        assert (LAUNCHER.parents[1] / ".venv" / "bin" / "python").exists()
        return
    assert result.returncode == 127
    assert "Python 3.12 or newer is required" in result.stderr and "dnf install python3.12" in result.stderr
    assert "Traceback" not in result.stderr


def test_launcher_refuses_an_unusable_override(tmp_path: Path) -> None:
    _wrapper(tmp_path / "python3", 'exec %s "$@"\n' % sys.executable)
    result = _run(tmp_path, SHIFTMULE_PYTHON=str(tmp_path / "nope"))
    assert result.returncode == 127 and "was not found" in result.stderr
    _too_old(tmp_path / "old")
    result = _run(tmp_path, SHIFTMULE_PYTHON=str(tmp_path / "old"))
    assert result.returncode == 127 and "is not Python 3.12 or newer" in result.stderr


def test_an_explicit_override_wins_even_when_another_interpreter_has_pyyaml(tmp_path: Path) -> None:
    """The override has no PyYAML; `python3` on PATH does. The override must
    still be the one that runs, with the vendored PyYAML."""
    marker = tmp_path / "used-the-override"
    _wrapper(tmp_path / "chosen", 'case "$1" in -m) : > %s ;; esac\nexec %s -S "$@"\n' % (marker, sys.executable))
    _wrapper(tmp_path / "python3", 'exec %s "$@"\n' % sys.executable)
    result = _run(tmp_path, SHIFTMULE_PYTHON=str(tmp_path / "chosen"))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("shiftmule ") and marker.exists()
