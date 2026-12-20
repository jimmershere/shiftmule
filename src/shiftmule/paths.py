from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def state_root() -> Path:
    """Where run records, the audit ledger and census postcards live: with the
    project when there is one (``./.shiftmule``), otherwise per-user state."""
    if Path(".shiftmule").is_dir():
        return Path(".")
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "shiftmule"


@dataclass(slots=True)
class ShiftMulePaths:
    root: Path
    shiftmule_dir: Path
    config_file: Path
    lock_file: Path
    state_dir: Path
    plans_dir: Path
    runs_dir: Path
    logs_dir: Path
    artifacts_dir: Path
    reports_dir: Path
    captures_dir: Path
    hooks_dir: Path
    profiles_dir: Path
    schedules_dir: Path


def build_paths(root: str | Path = ".") -> ShiftMulePaths:
    root_path = Path(root).resolve()
    shiftmule_dir = root_path / ".shiftmule"
    return ShiftMulePaths(
        root=root_path,
        shiftmule_dir=shiftmule_dir,
        config_file=shiftmule_dir / "config.ini",
        lock_file=shiftmule_dir / "shiftmule.lock",
        state_dir=shiftmule_dir / "state",
        plans_dir=shiftmule_dir / "plans",
        runs_dir=shiftmule_dir / "runs",
        logs_dir=shiftmule_dir / "logs",
        artifacts_dir=shiftmule_dir / "artifacts",
        reports_dir=shiftmule_dir / "reports",
        captures_dir=shiftmule_dir / "captures",
        hooks_dir=shiftmule_dir / "hooks",
        profiles_dir=shiftmule_dir / "profiles",
        schedules_dir=shiftmule_dir / "schedules",
    )


def ensure_runtime_dirs(root: str | Path = ".") -> ShiftMulePaths:
    paths = build_paths(root)
    for path in [
        paths.shiftmule_dir,
        paths.state_dir,
        paths.plans_dir,
        paths.runs_dir,
        paths.logs_dir,
        paths.artifacts_dir,
        paths.reports_dir,
        paths.captures_dir,
        paths.hooks_dir,
        paths.profiles_dir,
        paths.schedules_dir,
    ]:
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(0o700)
    return paths
