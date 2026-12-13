"""Resource task types: lint, the probe/enforce scripts, and the three run modes.

The ssh stub runs the remote command on this machine, so `file` and `line` are
exercised for real against a temp directory. System tools (sysctl, systemctl,
dpkg-query, getent, findmnt) are replaced by small fakes that keep their state
in files.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

from shiftmule.commands import playbook as pb_cmd
from shiftmule.playbook import resources
from shiftmule.playbook.engine import EX_DRIFT, lint_playbook
from shiftmule.playbook.inventory import Inventory

INVENTORY = {"hosts": {"box": {"address": "10.0.0.5", "user": "deploy"}}}


def _tool(bindir: Path, name: str, body: str) -> None:
    script = bindir / name
    script.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(body), encoding="utf-8")
    script.chmod(0o755)


@pytest.fixture()
def box(tmp_path: Path, monkeypatch) -> Path:
    """A fake host: ssh runs the command locally; returns the fake-state dir."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    _tool(bindir, "ssh", """\
        printf 'ssh\\n' >> "$SM_CALLS"
        while [ $# -gt 0 ] && [ "$1" != "--" ]; do shift; done
        shift
        exec sh -c "$*"
        """)
    _tool(bindir, "sudo", """\
        printf 'sudo\\n' >> "$SM_CALLS"
        [ "$1" = -n ] && shift
        exec "$@"
        """)
    _tool(bindir, "sysctl", """\
        if [ "$1" = -n ]; then shift; [ "$1" = -- ] && shift; cat "$SM_STATE_DIR/sysctl.$1" 2>/dev/null; exit 0; fi
        if [ "$1" = -w ]; then printf '%s\\n' "${2#*=}" > "$SM_STATE_DIR/sysctl.${2%%=*}"; fi
        """)
    _tool(bindir, "systemctl", """\
        verb=$1; shift; [ "$1" = -- ] && shift
        case "$verb" in
          is-enabled) cat "$SM_STATE_DIR/unit.$1.enabled" 2>/dev/null || { echo not-found; exit 1; } ;;
          is-active) cat "$SM_STATE_DIR/unit.$1.active" 2>/dev/null || { echo inactive; exit 3; } ;;
          enable) echo enabled > "$SM_STATE_DIR/unit.$1.enabled" ;;
          disable) echo disabled > "$SM_STATE_DIR/unit.$1.enabled" ;;
          start) echo active > "$SM_STATE_DIR/unit.$1.active" ;;
          stop) echo inactive > "$SM_STATE_DIR/unit.$1.active" ;;
        esac
        """)
    _tool(bindir, "dpkg-query", """\
        for last; do :; done
        [ -e "$SM_STATE_DIR/pkg.$last" ] && printf installed
        """)
    _tool(bindir, "apt-get", """\
        verb=$1; shift
        for a; do case "$a" in -*) ;; *) if [ "$verb" = install ]; then : > "$SM_STATE_DIR/pkg.$a"; else rm -f "$SM_STATE_DIR/pkg.$a"; fi ;; esac; done
        """)
    _tool(bindir, "getent", """\
        db=$1; shift; [ "$1" = -- ] && shift
        grep "^$1:" "$SM_STATE_DIR/$db" 2>/dev/null
        """)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SM_CALLS", str(tmp_path / "calls.log"))
    monkeypatch.setenv("SM_STATE_DIR", str(state))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for name in ("SHIFTMULE_SSH_INSECURE", "SHIFTMULE_SSH_KEY", "SHIFTMULE_INVENTORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    Path("inventory.yml").write_text(json.dumps(INVENTORY), encoding="utf-8")
    return state


def play(tasks: list[dict], **kwargs) -> int:
    Path("p.yml").write_text(json.dumps({"name": "p", "hosts": "all", "tasks": tasks}), encoding="utf-8")
    return pb_cmd.run_playbook("p.yml", **kwargs)


def lint(tasks: list[dict]) -> tuple[list[str], list[str]]:
    return lint_playbook({"name": "p", "hosts": "all", "tasks": tasks}, "p.yml", Inventory.from_dict(INVENTORY))


# -- lint ---------------------------------------------------------------------
def test_lint_catches_the_mistakes_that_would_hurt() -> None:
    problems, notes = lint([
        {"file": {"path": "/etc/shadow", "mode": 600}},
        {"file": {"path": "/x", "state": "gone"}},
        {"line": {"path": "/etc/ssh/sshd_config", "regexp": "^\\s*PermitRootLogin", "line": "PermitRootLogin no"}},
        {"line": {"path": "/f", "line": "a", "validate": "sshd -t"}},
        {"sysctl": {"name": "net.ipv4.ip_forward; reboot", "value": 0}},
        {"service": {"name": "sshd", "state": "stopped"}},
        {"service": {"name": "cups"}},
        {"user": {"name": "Bad Name"}},
        {"mount": {"path": "/tmp", "options": "noexec"}},
        {"shell": "true", "controls": ["CM-6"]},
    ])
    text = "\n".join(problems)
    assert "YAML reads 0600 as the number 384" in text
    assert "state must be one of: file, directory, absent" in text
    assert "write [[:space:]]" in text
    assert "validate must be a command containing %s" in text
    assert "is not a sysctl key" in text
    assert "refusing to stop or disable sshd" in text
    assert "give 'enabled', 'state', or both" in text
    assert "is not an account name" in text
    assert "options must be a list" in text
    assert "must look like FRAMEWORK:ID" in text
    assert notes == []


def test_lint_accepts_a_tagged_baseline_and_flags_what_is_destructive() -> None:
    problems, notes = lint([
        {"file": {"path": "/etc/shadow", "owner": "root", "mode": "0640"}, "become": True,
         "controls": ["NIST_SP_800_53:AC-6", "CMS_ARS:AC-6", "CIS:7.1.5"]},
        {"package": {"name": ["telnet"], "state": "absent"}},
        {"user": {"name": "games", "state": "absent"}, "become": True},
        {"user": {"name": "svc", "max_days": 60}},
        {"mount": {"path": "/tmp", "options": ["nodev", "nosuid"]}, "become": True},
    ])
    assert problems == []
    text = "\n".join(notes)
    assert "REMOVES packages" in text and "deletes the account" in text
    assert "needs root; add become: true" in text and "edits /etc/fstab" in text


# -- the three modes ----------------------------------------------------------
def test_dry_run_contacts_nothing_and_says_what_it_would_ensure(box: Path, capsys) -> None:
    rc = play([{"file": {"path": "/etc/motd", "mode": "0644"}}])
    out = capsys.readouterr().out
    assert rc == 0 and not Path(os.environ["SM_CALLS"]).exists()
    assert "[dry-run] file: ensure /etc/motd: mode 0644" in out and "--assess" in out
    assert not Path(os.environ["XDG_STATE_HOME"]).exists()


def test_file_assess_then_apply_then_idempotent(box: Path, tmp_path: Path, capsys) -> None:
    target = tmp_path / "conf" / "secret.key"
    tasks = [
        {"name": "dir", "file": {"path": str(target.parent), "state": "directory", "mode": "0750"}},
        {"name": "key", "file": {"path": str(target), "state": "file", "mode": "0600"},
         "controls": ["NIST_SP_800_53:AC-6", "CMS_ARS:AC-6"]},
        {"name": "note", "shell": "echo hi"},
    ]
    assert play(tasks, assess=True) == EX_DRIFT
    out = capsys.readouterr().out
    assert "DRIFT" in out and "does not exist" in out and "nothing was changed" in out
    assert "not a resource: not assessed" in out and not target.exists()

    assert play(tasks, apply_mode=True) == 0
    out = capsys.readouterr().out
    assert "(changed)" in out and "changed=2" in out
    assert stat.S_IMODE(target.stat().st_mode) == 0o600 and stat.S_IMODE(target.parent.stat().st_mode) == 0o750

    assert play(tasks, apply_mode=True) == 0
    assert "already correct" in capsys.readouterr().out
    assert play(tasks, assess=True) == 0
    assert "compliant=2 drift=0 not-assessed=1" in capsys.readouterr().out

    runs = sorted((Path(os.environ["XDG_STATE_HOME"]) / "shiftmule/.shiftmule/runs").iterdir())
    manifests = [json.loads((r / "run.json").read_text()) for r in runs]
    assert {m["mode"] for m in manifests} <= {"assess", "apply"}
    assert any(t.get("controls") == ["NIST_SP_800_53:AC-6", "CMS_ARS:AC-6"]
               for m in manifests for h in m["hosts"] for t in h["tasks"])


def test_assess_records_drift_and_the_ledger_says_which_mode(box: Path, tmp_path: Path, capsys) -> None:
    assert play([{"file": {"path": str(tmp_path / "nope"), "state": "file"}}], assess=True) == EX_DRIFT
    run_dir = next((Path(os.environ["XDG_STATE_HOME"]) / "shiftmule/.shiftmule/runs").iterdir())
    manifest = json.loads((run_dir / "run.json").read_text())
    assert manifest["status"] == "drift" and manifest["mode"] == "assess" and manifest["dry_run"] is True
    assert manifest["hosts"][0]["tasks"][0]["status"] == "drift"
    ledger = Path(os.environ["XDG_STATE_HOME"]) / "shiftmule/.shiftmule/audit/ledger.jsonl"
    assert json.loads(ledger.read_text().splitlines()[-1])["event"]["mode"] == "assess"


def test_file_absent_removes_a_file_but_never_a_full_directory(box: Path, tmp_path: Path, capsys) -> None:
    victim = tmp_path / "old.conf"
    victim.write_text("x")
    full = tmp_path / "full"
    (full / "keep").mkdir(parents=True)
    assert play([{"file": {"path": str(victim), "state": "absent"}}], apply_mode=True) == 0
    assert not victim.exists()
    assert play([{"file": {"path": str(full), "state": "absent"}}], apply_mode=True) == 1
    assert (full / "keep").is_dir()


# -- line ---------------------------------------------------------------------
SSHD = "# comment\n#PermitRootLogin prohibit-password\nPermitRootLogin yes\nPort 22\n"


def test_line_replaces_every_match_with_one_line_and_keeps_the_mode(box: Path, tmp_path: Path, capsys) -> None:
    conf = tmp_path / "sshd_config"
    conf.write_text(SSHD)
    conf.chmod(0o640)
    task = {"line": {"path": str(conf), "regexp": "^#?[[:space:]]*PermitRootLogin", "line": "PermitRootLogin no"}}
    assert play([task], assess=True) == EX_DRIFT
    assert "PermitRootLogin yes" not in capsys.readouterr().out  # file content never echoed
    assert play([task], apply_mode=True) == 0
    assert conf.read_text() == "# comment\nPermitRootLogin no\nPort 22\n"
    assert stat.S_IMODE(conf.stat().st_mode) == 0o640
    assert play([task], apply_mode=True) == 0 and "already correct" in capsys.readouterr().out
    assert [p.name for p in tmp_path.glob("sshd_config*")] == ["sshd_config"]  # no temp file left


def test_line_validate_failure_leaves_the_file_alone(box: Path, tmp_path: Path, capsys) -> None:
    conf = tmp_path / "sshd_config"
    conf.write_text(SSHD)
    task = {"line": {"path": str(conf), "regexp": "^Port", "line": "Port banana", "validate": "grep -q 'Port 22' %s"}}
    assert play([task], apply_mode=True) == 1
    assert conf.read_text() == SSHD and "validate failed" in capsys.readouterr().out
    assert [p.name for p in tmp_path.glob("sshd_config*")] == ["sshd_config"]


def test_line_absent_append_and_create(box: Path, tmp_path: Path, capsys) -> None:
    conf = tmp_path / "login.defs"
    conf.write_text("A 1\nB 2\n")
    assert play([{"line": {"path": str(conf), "regexp": "^A[[:space:]]", "state": "absent"}}], apply_mode=True) == 0
    assert play([{"line": {"path": str(conf), "line": "C 3"}}], apply_mode=True) == 0
    assert conf.read_text() == "B 2\nC 3\n"
    new = tmp_path / "new.conf"
    assert play([{"line": {"path": str(new), "line": "x = 1"}}], apply_mode=True) == 1
    assert play([{"line": {"path": str(new), "line": "x = 1", "create": True}}], apply_mode=True) == 0
    assert new.read_text() == "x = 1\n"


def test_values_are_data_not_shell(box: Path, tmp_path: Path, capsys) -> None:
    conf = tmp_path / "c"
    conf.write_text("")
    evil = "$(touch %s) `id` '; rm -rf /tmp/x #" % (tmp_path / "pwned")
    assert play([{"line": {"path": str(conf), "line": evil}}], apply_mode=True) == 0
    assert conf.read_text() == evil + "\n" and not (tmp_path / "pwned").exists()


# -- sysctl / service / package / user / group ----------------------------------
def test_sysctl_needs_both_the_live_value_and_the_saved_one(box: Path, tmp_path: Path, capsys) -> None:
    (box / "sysctl.net.ipv4.ip_forward").write_text("1\n")
    saved = tmp_path / "90-test.conf"
    saved.write_text("# keep me\nnet.ipv4.ip_forward=1\nvm.swappiness = 10\n")
    task = {"sysctl": {"name": "net.ipv4.ip_forward", "value": 0, "file": str(saved)}, "become": True}
    assert play([task], assess=True) == EX_DRIFT
    out = capsys.readouterr().out
    assert "live value is '1', want '0'" in out and "not persisted" in out
    assert play([task], apply_mode=True) == 0
    assert saved.read_text() == "# keep me\nvm.swappiness = 10\nnet.ipv4.ip_forward = 0\n"
    assert (box / "sysctl.net.ipv4.ip_forward").read_text() == "0\n"
    assert play([task], assess=True) == 0
    assert "sudo" in Path(os.environ["SM_CALLS"]).read_text()


def test_service_enable_start_and_disabled_when_not_installed(box: Path, capsys) -> None:
    (box / "unit.auditd.enabled").write_text("disabled\n")
    task = {"service": {"name": "auditd", "enabled": True, "state": "started"}}
    assert play([task], assess=True) == EX_DRIFT
    assert play([task], apply_mode=True) == 0
    assert (box / "unit.auditd.enabled").read_text() == "enabled\n" and (box / "unit.auditd.active").read_text() == "active\n"
    assert play([{"service": {"name": "telnet.socket", "enabled": False, "state": "stopped"}}], assess=True) == 0


def test_package_present_and_absent_always_use_sudo(box: Path, capsys) -> None:
    (box / "pkg.telnet").write_text("")
    tasks = [{"package": {"name": ["auditd", "aide"]}}, {"package": {"name": "telnet", "state": "absent"}}]
    assert play(tasks, assess=True) == EX_DRIFT
    out = capsys.readouterr().out
    assert "not installed: auditd aide" in out and "installed, want absent: telnet" in out
    assert "sudo" not in Path(os.environ["SM_CALLS"]).read_text()  # probing packages needs no root
    assert play(tasks, apply_mode=True) == 0
    assert (box / "pkg.auditd").exists() and (box / "pkg.aide").exists() and not (box / "pkg.telnet").exists()
    assert "sudo" in Path(os.environ["SM_CALLS"]).read_text()
    assert play(tasks, assess=True) == 0


def test_user_ageing_lock_and_group_are_read_from_getent(box: Path, capsys) -> None:
    (box / "passwd").write_text("svc:x:1001:1001::/home/svc:/bin/bash\n")
    (box / "shadow").write_text("svc:$6$hash:19000:0:99999:7:::\n")
    (box / "group").write_text("ops:x:2000:\n")
    tasks = [
        {"user": {"name": "svc", "state": "locked", "shell": "/usr/sbin/nologin", "max_days": 60, "min_days": 1}, "become": True},
        {"user": {"name": "ghost", "state": "absent"}},
        {"group": {"name": "ops", "gid": 2000}},
        {"group": {"name": "auditors"}},
    ]
    assert play(tasks, assess=True) == EX_DRIFT
    out = capsys.readouterr().out
    assert "shell is /bin/bash, want /usr/sbin/nologin" in out and "password is not locked" in out
    assert "max_days is 99999, want 60" in out and "min_days is 0, want 1" in out
    assert "group auditors does not exist" in out and "compliant=2 drift=2" in out
    (box / "shadow").write_text("svc:!$6$hash:19000:1:60:7:::\n")
    (box / "passwd").write_text("svc:x:1001:1001::/home/svc:/usr/sbin/nologin\n")
    assert play(tasks[:3], assess=True) == 0


def test_never_locks_or_deletes_the_login_account(box: Path, capsys) -> None:
    assert play([{"user": {"name": "deploy", "state": "locked"}, "become": True}], apply_mode=True) == 1
    assert "it is the account ShiftMule logs in as" in capsys.readouterr().out
    assert play([{"user": {"name": "deploy", "state": "absent"}}], assess=True) == 1


# -- mount: the scripts, run directly against a fake fstab -------------------------
def _run(script: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={**os.environ, **env})


def test_mount_adds_only_missing_options_and_restores_fstab_when_remount_fails(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fstab = tmp_path / "fstab"
    original = "# static\nUUID=1 / ext4 defaults 0 1\ntmpfs  /tmp  tmpfs  rw,nosuid  0 0\n"
    fstab.write_text(original)
    _tool(bindir, "findmnt", """\
        opts=OPTIONS; src=live
        while [ $# -gt 0 ]; do case "$1" in -s) src=tab ;; -M) mp=$2; shift ;; esac; shift; done
        if [ "$src" = live ]; then [ "$mp" = /tmp ] && echo "rw,nosuid,relatime"; exit 0; fi
        awk -v p="$mp" '$2==p{print $4}' "$FSTAB"
        """)
    _tool(bindir, "mount", 'exit "${MOUNT_RC:-0}"\n')
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "FSTAB": str(fstab)}

    class H:
        user, name = "deploy", "box"

    plan = resources.plan_resource("mount", {"path": "/tmp", "options": ["nodev", "nosuid", "noexec"]}, H)
    enforce = plan.enforce.replace("F=/etc/fstab", "F=%s" % fstab)
    probe = _run(plan.probe, env)
    assert resources.parse_state(probe.stdout) == ("drift", "/tmp mounted without: nodev noexec; fstab lacks: nodev noexec")

    failed = _run(enforce, {**env, "MOUNT_RC": "32"})
    assert failed.returncode == 1 and "restored" in failed.stderr and fstab.read_text() == original

    assert _run(enforce, env).returncode == 0
    assert fstab.read_text() == "# static\nUUID=1 / ext4 defaults 0 1\ntmpfs /tmp tmpfs rw,nosuid,nodev,noexec 0 0\n"
    assert _run(plan.enforce.replace("/tmp", "/srv"), env).returncode == 1  # not a mount: never invents one
