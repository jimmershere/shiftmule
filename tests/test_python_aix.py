"""AIX 7.2 / 7.3: the slice that is written, and the switch that keeps it off.

**Nothing here is a test on AIX.** No AIX system has run any of this. These
tests put stand-in ``uname``, ``lssrc`` and ``cksum`` on ``PATH`` and prove two
things on this machine:

* with the preview switch **off** (the default), an AIX host is refused
  everything except ``shell``: by the pre-flight check when its postcard is
  known, and by every resource script on the host when it is not;
* with the switch **on**, the slice behaves as designed against the stand-ins:
  POSIX ``file`` and ``line``, the tar copy with ``cksum -h SHA256``, and SRC
  subsystems read and never changed.

``lab/aix`` is what turns the second list into a claim, on a real LPAR.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from shiftmule.commands import playbook as pb_cmd
from shiftmule.playbook import resources, tarcopy
from shiftmule.yard import census, ladders, platforms, preflight

AIX = {"kernel": "AIX", "os_id": "aix", "os_version": "7300-02-02-2420", "arch": "powerpc", "init": "src",
       "checksum_tool": "cksum", "service_tool": "lssrc", "pkg": "installp", "lpar": "prodcore7",
       "has_cksum": "yes", "has_openssl": "yes", "has_rsync": "no", "has_tar": "yes", "has_bash": "no", "has_sudo": "no"}
LINUX = {"kernel": "Linux", "os_id": "ol", "os_version": "9.4", "init": "systemd", "checksum_tool": "sha256sum",
         "service_tool": "systemctl", "pkg": "dnf", "has_sha256sum": "yes", "has_rsync": "yes", "has_tar": "yes"}
HOST = SimpleNamespace(user="ops", name="aix01")
SHELLS = [s for s in ("sh", "bash", "dash", "ksh", "mksh") if shutil.which(s)]

# Stand-ins. lssrc prints what AIX prints: a header line, then one line whose
# last word is the status; an inoperative subsystem has no PID column.
STUBS = {
    "uname": '#!/bin/sh\ncase "$1" in -s) echo AIX ;; -p) echo powerpc ;; -m) echo 00F84C0C4C00 ;; -L) echo "7 prodcore7" ;; '
             '*) exec /usr/bin/uname "$@" ;; esac\n',
    "lssrc": """\
        #!/bin/sh
        [ "$1" = -s ] || exit 2
        [ -f "$SRC/$2" ] || { echo "0513-085 The $2 Subsystem is not on file." >&2; exit 1; }
        echo "Subsystem         Group            PID          Status "
        if [ "$(cat "$SRC/$2")" = active ]; then echo " $2             ssh              3408230      active"
        else echo " $2             ssh                           inoperative"; fi
        """,
    # AIX cksum -h SHA256, as IBM documents it. Anything else is the old CRC.
    "cksum": """\
        #!/bin/sh
        [ "$1" = -h ] && [ "$2" = SHA256 ] || { echo "cksum: 0653-xxx illegal option" >&2; exit 2; }
        printf '%s\\n' "$(sha256sum | cut -c1-64 | tr 'a-f' 'A-F')"
        """,
    "startsrc": '#!/bin/sh\necho "startsrc $*" >> "$SRC/calls.log"\n',
    "stopsrc": '#!/bin/sh\necho "stopsrc $*" >> "$SRC/calls.log"\n',
}


@pytest.fixture()
def aix(tmp_path: Path) -> dict:
    bindir, src = tmp_path / "bin", tmp_path / "src-state"
    bindir.mkdir()
    src.mkdir()
    for name, body in STUBS.items():
        (bindir / name).write_text(textwrap.dedent(body), encoding="utf-8")
        (bindir / name).chmod(0o755)
    (src / "sshd").write_text("active\n")
    (src / "qdaemon").write_text("inoperative\n")
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", SRC=str(src))
    return {"env": env, "src": src, "tmp": tmp_path, "bin": bindir}


@pytest.fixture()
def preview(monkeypatch) -> None:
    monkeypatch.setenv(platforms.AIX_PREVIEW_ENV, "1")


def run(shell: str, script: str, env: dict) -> tuple[int, str, str]:
    proc = subprocess.run([shell, "-c", script], capture_output=True, text=True, env=env)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def state_of(shell: str, kind: str, body: dict, env: dict) -> tuple[str, str]:
    rc, out, err = run(shell, resources.plan_resource(kind, body, HOST).probe, env)
    assert rc == 0, err
    return resources.parse_state(out)


def enforce(shell: str, kind: str, body: dict, env: dict) -> tuple[int, str]:
    rc, _, err = run(shell, resources.plan_resource(kind, body, HOST).enforce, env)
    return rc, err


# ---------------------------------------------------------------------------
# the switch is off: nothing but shell
# ---------------------------------------------------------------------------
EVERY_KIND = [("file", {"path": "/tmp/x", "state": "file"}), ("line", {"path": "/tmp/x", "line": "a=1"}),
              ("sysctl", {"name": "net.ipv4.ip_forward", "value": 0}), ("service", {"name": "sshd", "state": "started"}),
              ("package", {"name": "bos.rte"}), ("user", {"name": "ops"}), ("group", {"name": "ops"}),
              ("mount", {"path": "/tmp", "options": ["nosuid"]})]


def test_the_preview_switch_is_off_unless_it_is_exactly_one(monkeypatch) -> None:
    monkeypatch.delenv(platforms.AIX_PREVIEW_ENV, raising=False)
    assert platforms.aix_preview() is False
    for value in ("", "0", "yes", "true", "on", " 1"):
        monkeypatch.setenv(platforms.AIX_PREVIEW_ENV, value)
        assert platforms.aix_preview() is False, value
    monkeypatch.setenv(platforms.AIX_PREVIEW_ENV, "1")
    assert platforms.aix_preview() is True


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("kind,body", EVERY_KIND)
def test_every_resource_refuses_an_aix_host_by_default(aix: dict, shell: str, kind: str, body: dict, monkeypatch) -> None:
    monkeypatch.delenv(platforms.AIX_PREVIEW_ENV, raising=False)
    plan = resources.plan_resource(kind, body, HOST)
    for script in (plan.probe, plan.enforce):
        assert script.startswith("SM_AIX_PREVIEW=0\n")
        rc, out, err = run(shell, script, aix["env"])
        assert rc == 4 and "AIX is census only in this release" in err and "SM_STATE" not in out
    assert not (aix["src"] / "calls.log").exists()


def test_aix_stays_census_only_and_claims_no_verb(monkeypatch, preview) -> None:
    """The switch changes what runs. It does not change what is claimed."""
    assert platforms.platform_for(AIX) is platforms.AIX and platforms.AIX.tier == platforms.CENSUS_ONLY
    claimed = [verb for verb, status in platforms.AIX.verbs if status == platforms.YES and verb != "census"]
    assert claimed == []
    assert any(note.startswith("Stub: never run against a real AIX LPAR") for note in platforms.AIX.notes)


def test_preflight_names_every_resource_task_on_aix_by_default(monkeypatch) -> None:
    monkeypatch.delenv(platforms.AIX_PREVIEW_ENV, raising=False)
    doc = {"tasks": [{"name": "dir", "file": {"path": "/x", "state": "directory"}},
                     {"name": "say", "shell": "uname -s"},
                     {"name": "copy", "sync": {"src": "./a/", "dest": "/b"}},
                     {"name": "sshd", "service": {"name": "sshd", "state": "started"}},
                     {"name": "guarded", "file": {"path": "/y"}, "when": "host.kind == 'linux'"}]}
    assert preflight.playbook_problems(doc, AIX) == [
        "dir: AIX is census only in this release; file is not run there",
        "copy: sync needs rsync on the host, and this one has none; AIX has no copy by tar in this release",
        "sshd: AIX is census only in this release; service is not run there"]
    assert preflight.playbook_problems(doc, dict(AIX, has_rsync="yes"))[1].startswith("sshd:"), "with rsync a copy is a copy"
    assert preflight.playbook_problems({"tasks": [{"fetch": {"src": "stdout:reg", "dest": "./x"}}]}, AIX) == []
    assert preflight.playbook_problems(doc, LINUX) == []
    assert preflight.playbook_problems({"tasks": [{"shell": "oslevel -s"}]}, AIX) == [], "shell is the operator's own command"
    assert ladders.sync_method(AIX) == "rsync", "no tar road for AIX without the switch"


# ---------------------------------------------------------------------------
# the switch is on: the slice, against stand-ins
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_file_and_line_take_the_posix_path_on_aix(aix: dict, shell: str, preview) -> None:
    env, tmp = aix["env"], aix["tmp"]
    me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    d = {"path": str(tmp / "lab"), "state": "directory", "owner": me, "mode": "0750"}
    assert state_of(shell, "file", d, env)[0] == "drift"
    assert enforce(shell, "file", d, env) == (0, "") and state_of(shell, "file", d, env) == ("ok", "")
    conf = tmp / "lab" / "app.conf"
    line = {"path": str(conf), "regexp": "^workers", "line": "workers = 4", "create": True}
    assert enforce(shell, "line", line, env) == (0, "") and conf.read_text() == "workers = 4\n"
    conf.write_text("workers = 9\nlisten = 8081\n")
    conf.chmod(0o640)
    assert "the line is not in" in state_of(shell, "line", line, env)[1]
    assert enforce(shell, "line", line, env) == (0, "")
    assert conf.read_text() == "workers = 4\nlisten = 8081\n" and oct(conf.stat().st_mode & 0o777) == "0o640"
    assert state_of(shell, "line", line, env) == ("ok", "")
    assert resources.plan_resource("file", d, HOST).probe.startswith("SM_AIX_PREVIEW=1\n")


@pytest.mark.parametrize("shell", SHELLS)
def test_src_subsystems_are_read_and_never_changed(aix: dict, shell: str, preview) -> None:
    env, src = aix["env"], aix["src"]
    assert state_of(shell, "service", {"name": "sshd", "state": "started"}, env) == ("ok", "")
    assert state_of(shell, "service", {"name": "qdaemon", "state": "stopped"}, env) == ("ok", "")
    assert state_of(shell, "service", {"name": "sshd", "state": "stopped"}, env) == ("drift", "sshd is active, want inoperative")
    assert state_of(shell, "service", {"name": "qdaemon", "state": "started"}, env) == ("drift", "qdaemon is inoperative, want active")
    # Drift is reported. Repairing it is the operator's, in this release.
    for body in ({"name": "qdaemon", "state": "started"}, {"name": "sshd", "state": "started"}):
        rc, err = enforce(shell, "service", body, env)
        assert rc == 1 and "ShiftMule reads SRC subsystems and does not start or stop one" in err
    assert not (src / "calls.log").exists(), "startsrc and stopsrc are never run"
    assert (src / "sshd").read_text() == "active\n" and (src / "qdaemon").read_text() == "inoperative\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_src_refuses_what_it_cannot_mean(aix: dict, shell: str, preview) -> None:
    for body, why in (
            ({"name": "sshd.service", "state": "started"}, "is not an SRC subsystem name"),
            ({"name": "svc:/network/ssh:default", "state": "started"}, "is not an SRC subsystem name"),
            ({"name": "-s", "state": "started"}, "is not an SRC subsystem name"),
            ({"name": "sshd", "enabled": True}, "SRC has no enabled-at-boot switch"),
            ({"name": "sshd", "enabled": True, "state": "started"}, "SRC has no enabled-at-boot switch"),
            ({"name": "nosuch", "state": "started"}, "no SRC subsystem named 'nosuch'")):
        plan = resources.plan_resource("service", body, HOST)
        for script in (plan.probe, plan.enforce):
            rc, out, err = run(shell, script, aix["env"])
            assert rc == 4 and why in err and "SM_STATE" not in out, body


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("kind,body,why", [
    ("package", {"name": "bos.rte"}, "package has no form on AIX in this release: installp is not driven"),
    ("user", {"name": "ops"}, "user is Linux only: it has no form on AIX"),
    ("group", {"name": "ops"}, "group is Linux only: it has no form on AIX"),
    ("sysctl", {"name": "net.ipv4.ip_forward", "value": 0}, "sysctl is Linux only"),
    ("mount", {"path": "/tmp", "options": ["nosuid"]}, "mount is Linux only")])
def test_what_has_no_aix_form_is_refused_even_under_the_switch(aix: dict, shell: str, kind, body, why, preview) -> None:
    rc, out, err = run(shell, resources.plan_resource(kind, body, HOST).probe, aix["env"])
    assert rc == 4 and why in err and "SM_STATE" not in out


def test_preflight_under_the_switch_lets_the_slice_through_and_names_the_rest(preview) -> None:
    doc = {"tasks": [{"name": "dir", "file": {"path": "/x", "state": "directory"}},
                     {"name": "conf", "line": {"path": "/x/a", "line": "a=1"}},
                     {"name": "sshd", "service": {"name": "sshd", "state": "started"}},
                     {"name": "copy", "sync": {"src": "./a/", "dest": "/b"}}]}
    assert preflight.playbook_problems(doc, AIX) == []
    doc = {"tasks": [{"name": "pkg", "package": {"name": "bos.rte"}},
                     {"name": "grp", "group": {"name": "ops"}},
                     {"name": "unit", "service": {"name": "sshd.service", "state": "started"}},
                     {"name": "boot", "service": {"name": "sshd", "enabled": True}},
                     {"name": "mirror", "sync": {"src": "./a/", "dest": "/b", "delete": True}}]}
    assert preflight.playbook_problems(doc, AIX) == [
        "pkg: package has no form on AIX",
        "grp: group has no form on AIX",
        "unit: 'sshd.service' looks like a systemd unit; on this host services are SRC subsystems (see lssrc -a)",
        "boot: SRC has no enabled-at-boot switch, so 'enabled' has no form on AIX; give 'state' alone",
        "mirror: delete: true needs rsync on the host; the tar copy never removes a file"]
    assert ladders.sync_method(AIX) == "tar"
    assert ladders.sync_method(dict(AIX, has_rsync="yes")) == "rsync", "an LPAR with rsync from the Toolbox keeps rsync"


# ---------------------------------------------------------------------------
# the tar copy with AIX's checksum
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_the_aix_rung_is_tried_not_assumed(aix: dict, shell: str) -> None:
    """`cksum -h SHA256` arrived in 7.2 TL2. The script asks the host by
    running it; a host that does not take the flag falls to the next rung."""
    target = aix["tmp"] / "a file.conf"
    target.write_bytes(b"PermitRootLogin no\n")
    want = hashlib.sha256(target.read_bytes()).hexdigest()
    script = ladders.SUM_FUNCTION + 'echo "$SM_SUM $(sm_sum "$1")"\n'
    out = subprocess.run([shell, "-c", script, "x", str(target)], capture_output=True, text=True, env=aix["env"]).stdout.strip()
    assert out == "cksum " + want, "upper-case hex from cksum is read as the same number"
    # An older AIX: cksum has no -h. The ladder moves on and still agrees.
    (aix["bin"] / "cksum").write_text('#!/bin/sh\necho "cksum: illegal option -- h" >&2\nexit 2\n')
    out = subprocess.run([shell, "-c", script, "x", str(target)], capture_output=True, text=True, env=aix["env"]).stdout.strip()
    tool, _, digest = out.partition(" ")
    assert tool in ("sha256sum", "sha256", "openssl") and digest == want
    # Off AIX the rung is never reached, whatever cksum is on PATH.
    plain = dict(aix["env"], PATH=os.pathsep.join(p for p in aix["env"]["PATH"].split(os.pathsep) if p != str(aix["bin"])))
    out = subprocess.run([shell, "-c", script, "x", str(target)], capture_output=True, text=True, env=plain).stdout.strip()
    assert not out.startswith("cksum ")


@pytest.mark.parametrize("shell", SHELLS)
def test_tar_copy_against_a_stand_in_aix(aix: dict, shell: str) -> None:
    src = aix["tmp"] / "tree"
    (src / "conf.d").mkdir(parents=True)
    (src / "role").write_text("core\n")
    (src / "conf.d" / "app.conf").write_text("workers = 4\n")
    dest = aix["tmp"] / "far" / "etc"

    def wrap(script: str) -> list[str]:
        return ["env", "PATH=%s" % aix["env"]["PATH"], shell, "-c", script]

    first = tarcopy.copy(tarcopy.list_local(str(src) + "/"), str(dest), wrap)
    assert (first.sent, first.tool) == (3, "cksum") and (dest / "conf.d" / "app.conf").read_text() == "workers = 4\n"
    assert tarcopy.copy(tarcopy.list_local(str(src) + "/"), str(dest), wrap).sent == 0
    (dest / "role").write_text("edited\n")
    assert tarcopy.copy(tarcopy.list_local(str(src) + "/"), str(dest), wrap).sent == 1
    assert (dest / "role").read_text() == "core\n"


# ---------------------------------------------------------------------------
# census and a run
# ---------------------------------------------------------------------------
def test_census_reports_the_processor_not_the_machine_id_on_aix(aix: dict) -> None:
    (aix["bin"] / "oslevel").write_text('#!/bin/sh\necho 7300-02-02-2420\n')
    (aix["bin"] / "oslevel").chmod(0o755)
    proc = subprocess.run(["sh", "-s"], input=census.script_text(), capture_output=True, text=True, env=aix["env"])
    facts = census.parse_facts(proc.stdout)
    assert facts["census_end"] == "1" and facts["kernel"] == "AIX"
    assert facts["arch"] == "powerpc", "uname -p; uname -m on AIX is a machine id"
    assert facts["lpar"] == "prodcore7" and facts["has_lssrc"] == "yes"
    if not Path("/etc/os-release").exists():
        assert facts["os_id"] == "aix" and facts["os_version"] == "7300-02-02-2420"


@pytest.fixture()
def project(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / ".shiftmule").mkdir()
    (tmp_path / "inventory.yml").write_text("defaults: {user: ops}\nhosts:\n  app01: {}\n  aix01: {}\n", encoding="utf-8")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.chdir(tmp_path)
    cards = [{"host": name, "address": name, "ok": True, "taken_at": "2099-01-01T00:00:00Z", "facts": facts,
              "family": census.family_of(facts), "tier": platforms.platform_for(facts).tier, "clock_skew_sec": 0, "uek": False}
             for name, facts in (("app01", LINUX), ("aix01", AIX))]
    census.store(cards, ".", "20990101T000000Z")
    (tmp_path / "base.yml").write_text(textwrap.dedent("""\
        name: base
        hosts: all
        tasks:
          - name: state directory
            file: {path: /var/lib/app, state: directory}
          - name: copy
            sync: {src: ./files/, dest: /etc/app}
        """), encoding="utf-8")
    return tmp_path


def test_a_run_skips_the_aix_host_by_name_and_plans_the_rest(project: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv(platforms.AIX_PREVIEW_ENV, raising=False)
    assert pb_cmd.run_playbook("base.yml") == 0
    out = capsys.readouterr().out
    assert "aix01: state directory: AIX is census only in this release; file is not run there" in out
    assert "aix01: copy: sync needs rsync on the host, and this one has none" in out
    assert "skipped — state directory: AIX is census only in this release; file is not run there (and 1 more). Nothing was run on this host." in out
    assert "app01            planned" in out and "1 host(s) skipped by the platform check" in out
    assert pb_cmd.run_playbook("base.yml", limit="aix01") == pb_cmd.EX_CONTRACT


def test_exec_reads_the_postcard_too_and_uses_sh_where_there_is_no_bash(project: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv(platforms.AIX_PREVIEW_ENV, raising=False)
    assert pb_cmd.run_exec("aix01", ["oslevel -s"]) == 0
    out = capsys.readouterr().out
    assert "sh -c " in out and "oslevel -s" in out and "bash -c" not in out
    assert pb_cmd.run_exec("app01", ["uptime"]) == 0
    assert "bash -c uptime" in capsys.readouterr().out


def test_under_the_switch_the_dry_run_shows_the_slice_and_says_it_is_unproven(project: Path, capsys, preview) -> None:
    assert pb_cmd.run_playbook("base.yml", limit="aix01") == 0
    out = capsys.readouterr().out
    assert "census only" not in out
    assert "tar copy ./files/ -> aix01:/etc/app  (the census shows no rsync on this host)" in out
    assert "sh -c" in out and "bash -c" not in out, "the census says this host has no bash"
