"""Solaris 11.4 and illumos: the SunOS branch of every script, off the real machines.

``lab/sunos`` runs these same scripts against real kernels (Oracle Solaris 11.4
in a global and a non-global zone, and OmniOS). That is the proof. These tests
are the regression net beside it: they put stand-in ``uname``, ``svcs``,
``svcadm``, ``svcprop`` and ``pkg`` on ``PATH`` and run the scripts under the
shells this machine has, so a change that breaks the SunOS branch fails here
in seconds instead of in a virtual machine.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from shiftmule.commands import playbook as pb_cmd
from shiftmule.playbook import resources, tarcopy
from shiftmule.playbook.engine import Runner, Sink, lint_playbook
from shiftmule.playbook.inventory import Inventory
from shiftmule.yard import census, ladders, platforms, preflight

SOLARIS = {"kernel": "SunOS", "os_id": "solaris", "os_version": "11.4", "os_build": "11.4.90.0.0.212.0", "arch": "amd64",
           "init": "smf", "checksum_tool": "digest", "service_tool": "svcs", "pkg": "pkg", "zone": "global",
           "has_digest": "yes", "has_rsync": "yes", "has_tar": "yes", "has_bash": "yes", "has_sha256sum": "yes"}
SOLARIS_NO_RSYNC = dict(SOLARIS, has_rsync="no", zone="z1")
OMNIOS = dict(SOLARIS, os_id="omnios", os_version="r151060", os_build="151060.0.2026.10.22")
LINUX = {"kernel": "Linux", "os_id": "ol", "os_version": "9.4", "init": "systemd", "checksum_tool": "sha256sum",
         "service_tool": "systemctl", "pkg": "dnf", "has_sha256sum": "yes", "has_rsync": "yes", "has_tar": "yes"}
AIX = {"kernel": "AIX", "os_id": "aix", "os_version": "7300-02-02-2420", "init": "src", "checksum_tool": "cksum",
       "service_tool": "lssrc", "pkg": "installp", "has_rsync": "no", "has_tar": "yes"}
HOST = SimpleNamespace(user="mule", name="sol114")
SHELLS = [s for s in ("sh", "bash", "dash", "ksh") if shutil.which(s)]
CRON = "svc:/system/cron:default"

# Stand-ins that keep their state in two directories. SMF: one .state and one
# .enabled file per instance. IPS: one empty file per installed package.
STUBS = {
    "uname": '#!/bin/sh\n[ "$1" = -s ] && { echo SunOS; exit 0; }\nexec /usr/bin/uname "$@"\n',
    # svcs -H -o state FMRI
    "svcs": """\
        #!/bin/sh
        for last; do :; done
        key=$(printf '%s' "$last" | sed 's|^svc:/||; s|/|_|g')
        case "$key" in *'*'*) echo online; echo online; exit 0 ;; esac
        [ -f "$SMF/$key.state" ] || { echo "svcs: Pattern '$last' doesn't match any instances" >&2; exit 1; }
        cat "$SMF/$key.state"
        """,
    # svcprop -c -p general/enabled FMRI. Without -c it answers "true" whatever
    # the setting is, which is what illumos does after a persistent disable.
    "svcprop": """\
        #!/bin/sh
        for last; do :; done
        key=$(printf '%s' "$last" | sed 's|^svc:/||; s|/|_|g')
        case " $* " in *" -c "*) cat "$SMF/$key.enabled" ;; *) echo true ;; esac
        """,
    # svcadm enable|disable [-s] [-t] FMRI
    "svcadm": """\
        #!/bin/sh
        verb=$1; temp=no
        for last; do case "$last" in -*t*) temp=yes ;; esac; done
        key=$(printf '%s' "$last" | sed 's|^svc:/||; s|/|_|g')
        echo "$verb temp=$temp $last" >> "$SMF/calls.log"
        case "$verb" in
          enable) echo online > "$SMF/$key.state"; [ $temp = yes ] || echo true > "$SMF/$key.enabled" ;;
          disable) echo disabled > "$SMF/$key.state"; [ $temp = yes ] || echo false > "$SMF/$key.enabled" ;;
        esac
        """,
    # pkg list -H -- NAME | pkg install|uninstall --deny-new-be -- NAME...
    "pkg": """\
        #!/bin/sh
        verb=$1; shift
        echo "$verb $*" >> "$IPS/calls.log"
        while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done
        shift
        if [ -f "$IPS/busy" ]; then
          mv "$IPS/busy" "$IPS/was-busy"
          echo "pkg: The image cannot be modified as it is currently in use by another package client." >&2; exit 7
        fi
        case "$verb" in
          list) for p; do [ -f "$IPS/pkg.$(printf '%s' "$p" | tr / _)" ] || exit 1; done ;;
          install) changed=0
            for p; do
              case "$p" in nosuch/*) echo "pkg install: no such package $p" >&2; exit 1 ;; esac
              f="$IPS/pkg.$(printf '%s' "$p" | tr / _)"
              [ -f "$f" ] || { : > "$f"; changed=1; }
            done
            [ $changed = 1 ] || exit 4 ;;
          uninstall) for p; do mv "$IPS/pkg.$(printf '%s' "$p" | tr / _)" "$IPS/removed.$$" 2>/dev/null || true; done ;;
        esac
        """,
    "sleep": "#!/bin/sh\nexit 0\n",
}


@pytest.fixture()
def sunos(tmp_path: Path) -> dict:
    """A stand-in SunOS: uname, SMF and IPS as shell scripts over a state directory."""
    bindir, smf, ips = tmp_path / "bin", tmp_path / "smf", tmp_path / "ips"
    for d in (bindir, smf, ips):
        d.mkdir()
    for name, body in STUBS.items():
        (bindir / name).write_text(textwrap.dedent(body), encoding="utf-8")
        (bindir / name).chmod(0o755)
    (smf / "system_cron:default.state").write_text("online\n")
    (smf / "system_cron:default.enabled").write_text("true\n")
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", SMF=str(smf), IPS=str(ips))
    return {"env": env, "smf": smf, "ips": ips, "tmp": tmp_path}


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
# file / line: POSIX tools only
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_file_reads_mode_owner_and_type_without_gnu_stat(sunos: dict, shell: str) -> None:
    env, tmp = sunos["env"], sunos["tmp"]
    me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    # Every mode a config tree meets, setuid, setgid and sticky included, with
    # and without the execute bit under them (ls prints s or S, t or T).
    for mode in ("400", "640", "644", "755", "1777", "2644", "2755", "4755", "4644", "6755", "7777", "1644"):
        for kind in ("file", "directory"):
            path = tmp / ("%s-%s" % (kind, mode))
            body = {"path": str(path), "state": kind, "owner": me, "mode": mode.zfill(4)}
            assert state_of(shell, "file", body, env)[0] == "drift"
            assert enforce(shell, "file", body, env) == (0, "")
            assert state_of(shell, "file", body, env) == ("ok", ""), "%s mode %s" % (kind, mode)
            assert oct(path.stat().st_mode & 0o7777)[2:] == mode
    path = tmp / "file-644"
    assert "mode is 644, want 600" in state_of(shell, "file", {"path": str(path), "mode": "0600"}, env)[1]
    assert "is a regular file, not a directory" in state_of(shell, "file", {"path": str(path), "state": "directory"}, env)[1]
    assert "owner is %s, want nobody" % me in state_of(shell, "file", {"path": str(path), "owner": "nobody"}, env)[1]
    assert enforce(shell, "file", {"path": str(path), "state": "absent"}, env)[0] == 0 and not path.exists()


def test_the_sunos_branch_of_file_never_calls_gnu_stat() -> None:
    posix = resources._STAT.split("else", 1)[1]
    assert "stat -c" not in posix and "LC_ALL=C ls -ld" in posix
    assert "stat -c" in resources._STAT.split("else", 1)[0], "Linux keeps the path it always took"


@pytest.mark.parametrize("shell", SHELLS)
def test_line_edits_with_posix_tools_and_keeps_the_mode(sunos: dict, shell: str) -> None:
    env, conf = sunos["env"], sunos["tmp"] / "sshd_config"
    conf.write_text("Port 22\n#MaxAuthTries 6\nUsePAM yes\n")
    conf.chmod(0o640)
    body = {"path": str(conf), "regexp": "^#?MaxAuthTries", "line": "MaxAuthTries 4"}
    assert state_of(shell, "line", body, env)[0] == "drift"
    assert enforce(shell, "line", body, env) == (0, "")
    assert conf.read_text() == "Port 22\nMaxAuthTries 4\nUsePAM yes\n" and oct(conf.stat().st_mode & 0o777) == "0o640"
    assert state_of(shell, "line", body, env) == ("ok", "")
    odd = {"path": str(conf), "line": "it's a \"quoted\" $line with \\ backslash"}
    assert enforce(shell, "line", odd, env) == (0, "") and conf.read_text().endswith(odd["line"] + "\n")
    # validate failing leaves the file as it was and no temporary file behind.
    before = conf.read_text()
    rc, err = enforce(shell, "line", {"path": str(conf), "line": "Bogus yes", "validate": "false %s"}, env)
    assert rc == 1 and "left unchanged" in err and conf.read_text() == before
    assert [p.name for p in conf.parent.iterdir() if ".shiftmule." in p.name] == []
    # A symbolic link is refused, not replaced by a regular file.
    link = sunos["tmp"] / "link.conf"
    link.symlink_to(conf)
    rc, err = enforce(shell, "line", {"path": str(link), "line": "x=1"}, env)
    assert rc == 1 and "is a symbolic link; name the file it points to" in err and link.is_symlink()
    assert enforce(shell, "line", {"path": str(conf), "regexp": "^MaxAuthTries", "state": "absent"}, env) == (0, "")
    assert "MaxAuthTries" not in conf.read_text()


# ---------------------------------------------------------------------------
# service: SMF
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_service_speaks_smf_and_keeps_temporary_apart_from_persistent(sunos: dict, shell: str) -> None:
    env, smf = sunos["env"], sunos["smf"]

    def last_call() -> str:
        return (smf / "calls.log").read_text().splitlines()[-1]

    both = {"name": CRON, "enabled": True, "state": "started"}
    assert state_of(shell, "service", both, env) == ("ok", "")
    # `state` alone is a change until the next boot: -t, and the boot setting stays.
    stop = {"name": "system/cron:default", "state": "stopped"}
    assert "is online, want disabled" in state_of(shell, "service", stop, env)[1]
    assert enforce(shell, "service", stop, env) == (0, "")
    assert last_call() == "disable temp=yes system/cron:default"
    assert state_of(shell, "service", stop, env) == ("ok", "")
    assert state_of(shell, "service", {"name": CRON, "enabled": True}, env) == ("ok", ""), "still enabled at boot"
    assert "is disabled, want online" in state_of(shell, "service", both, env)[1]
    # `enabled` is the persistent switch, and it is read with svcprop -c.
    off = {"name": CRON, "enabled": False}
    assert "is enabled at boot" in state_of(shell, "service", off, env)[1]
    assert enforce(shell, "service", off, env) == (0, "") and last_call() == "disable temp=no " + CRON
    assert state_of(shell, "service", off, env) == ("ok", "")
    assert enforce(shell, "service", both, env) == (0, "") and last_call() == "enable temp=no " + CRON
    assert state_of(shell, "service", both, env) == ("ok", "")


@pytest.mark.parametrize("shell", SHELLS)
def test_service_refuses_what_smf_cannot_mean(sunos: dict, shell: str) -> None:
    env, smf = sunos["env"], sunos["smf"]
    for body, why in (
            ({"name": "cron", "state": "started"}, "is not an SMF service: on this host a name must be an FMRI with a colon"),
            ({"name": "sshd.service", "state": "started"}, "is not an SMF service"),
            ({"name": CRON, "enabled": True, "state": "stopped"}, "enabled: true with state: stopped cannot both hold"),
            ({"name": CRON, "enabled": False, "state": "started"}, "enabled: false with state: started cannot both hold"),
            ({"name": "-s:default", "state": "started"}, "is not an SMF service name"),
            ({"name": "nosuch/thing:default", "state": "started"}, "no SMF service instance matches"),
            ({"name": "svc:/milestone/*:default", "state": "started"}, "matches more than one SMF instance")):
        plan = resources.plan_resource("service", body, HOST)
        for script in (plan.probe, plan.enforce):
            rc, out, err = run(shell, script, env)
            assert rc == 4 and why in err and "SM_STATE" not in out, body
    assert not (smf / "calls.log").exists(), "a refusal never reaches svcadm"
    # Maintenance is reported and left for the operator.
    (smf / "system_cron:default.state").write_text("maintenance\n")
    rc, err = enforce(shell, "service", {"name": CRON, "state": "started"}, env)
    assert rc == 1 and "is in maintenance. ShiftMule does not clear it" in err and not (smf / "calls.log").exists()


def test_ssh_is_protected_by_fmri_as_well_as_by_unit_name() -> None:
    for name in ("svc:/network/ssh:default", "network/ssh:default"):
        for body in ({"name": name, "state": "stopped"}, {"name": name, "enabled": False}):
            assert "ShiftMule reaches the host over SSH" in resources.plan_resource("service", body, HOST).refuse
        assert resources.plan_resource("service", {"name": name, "state": "started"}, HOST).refuse == ""
    assert resources.plan_resource("service", {"name": "network/ssh-agent:default", "state": "stopped"}, HOST).refuse == ""


# ---------------------------------------------------------------------------
# package: IPS
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_package_speaks_ips_without_a_boot_environment(sunos: dict, shell: str) -> None:
    env, ips = sunos["env"], sunos["ips"]
    want = {"name": ["shell/watch", "network/rsync"]}
    assert state_of(shell, "package", want, env) == ("drift", "not installed: shell/watch network/rsync")
    assert enforce(shell, "package", want, env) == (0, "")
    assert state_of(shell, "package", want, env) == ("ok", "")
    assert "install --deny-new-be -- shell/watch network/rsync" in (ips / "calls.log").read_text()
    assert "--accept" not in (ips / "calls.log").read_text(), "no licence is accepted on the operator's behalf"
    # pkg exit 4 (nothing to do) is success; a package that does not exist is not.
    assert enforce(shell, "package", want, env) == (0, "")
    rc, err = enforce(shell, "package", {"name": "nosuch/pkg"}, env)
    assert rc == 1 and "no such package" in err
    gone = {"name": "network/rsync", "state": "absent"}
    assert state_of(shell, "package", gone, env) == ("drift", "installed, want absent: network/rsync")
    assert enforce(shell, "package", gone, env) == (0, "") and state_of(shell, "package", gone, env) == ("ok", "")
    # Another pkg client holds the image (a global zone and its zone): wait, then go.
    (ips / "busy").write_text("")
    rc, err = enforce(shell, "package", {"name": "network/rsync"}, env)
    assert rc == 0 and "waiting 10s (try 1 of 6)" in err and (ips / "pkg.network_rsync").exists()


def test_an_ips_name_on_a_linux_host_is_refused_not_passed_to_apt() -> None:
    script = resources.plan_resource("package", {"name": "network/rsync"}, HOST).probe
    rc, out, err = run("sh", script, dict(os.environ))
    if rc == 4 and "package needs apt-get" in err:
        pytest.skip("no package manager on this machine")
    assert rc == 4 and "'network/rsync' is an IPS package name (it has a slash)" in err and "SM_STATE" not in out


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("kind,body", [("sysctl", {"name": "net.ipv4.ip_forward", "value": 0}), ("user", {"name": "ops"}),
                                       ("group", {"name": "ops"}), ("mount", {"path": "/tmp", "options": ["nosuid"]})])
def test_linux_only_resources_say_so_and_stop(sunos: dict, shell: str, kind: str, body: dict) -> None:
    rc, out, err = run(shell, resources.plan_resource(kind, body, HOST).probe, sunos["env"])
    assert rc == 4 and "%s is Linux only: it has no form on SunOS" % kind in err and "SM_STATE" not in out


def test_lint_takes_an_fmri_and_an_ips_name() -> None:
    doc = {"name": "p", "hosts": [{"name": "h", "address": "h"}], "tasks": [
        {"service": {"name": "svc:/system/cron:default", "state": "started"}},
        {"service": {"name": "network/ssh:default", "enabled": True}},
        {"package": {"name": ["network/rsync", "ooce/file/tree"]}},
        {"service": {"name": "sshd.service", "state": "started"}}]}
    assert lint_playbook(doc, "p.yml")[0] == []
    doc["tasks"] = [{"service": {"name": "cron; id", "state": "started"}}, {"package": {"name": "a b"}}]
    assert len(lint_playbook(doc, "p.yml")[0]) == 2
    doc["tasks"] = [{"service": {"name": "svc:/network/ssh:default", "state": "stopped"}}]
    assert "refusing to stop or disable" in lint_playbook(doc, "p.yml")[0][0]


# ---------------------------------------------------------------------------
# pre-flight
# ---------------------------------------------------------------------------
LINUX_PLAYBOOK = {"tasks": [
    {"name": "group", "group": {"name": "ops"}},
    {"name": "svc", "service": {"name": "cron.service", "state": "started"}},
    {"name": "fwd", "sysctl": {"name": "net.ipv4.ip_forward", "value": 0}},
    {"name": "mirror", "sync": {"src": "./a/", "dest": "/b", "delete": True}},
    {"name": "templated", "service": {"name": "{{ host.unit }}", "state": "started"}}]}


def test_preflight_names_what_a_sunos_host_cannot_take() -> None:
    assert preflight.playbook_problems(LINUX_PLAYBOOK, None) == [], "no postcard: nothing is said"
    assert preflight.playbook_problems(LINUX_PLAYBOOK, LINUX) == []
    assert preflight.playbook_problems(LINUX_PLAYBOOK, AIX)[0] == "group: AIX is census only in this release; group is not run there"
    sol = preflight.playbook_problems(LINUX_PLAYBOOK, SOLARIS)
    assert sol == ["group: group is Linux only and has no form on Solaris 11.4",
                   "svc: 'cron.service' is not an SMF service: on this host a name must be an FMRI with a colon, "
                   "such as network/ssh:default",
                   "fwd: sysctl is Linux only and has no form on Solaris 11.4"]
    assert preflight.playbook_problems(LINUX_PLAYBOOK, OMNIOS)[0].endswith("has no form on illumos (OmniOS)")
    # delete: true is only a problem where the copy would go by tar.
    assert preflight.playbook_problems(LINUX_PLAYBOOK, SOLARIS_NO_RSYNC)[-1] == \
        "mirror: delete: true needs rsync on the host; the tar copy never removes a file"
    smf = {"tasks": [{"service": {"name": CRON, "enabled": True, "state": "stopped"}},
                     {"package": {"name": "network/rsync"}}]}
    assert preflight.playbook_problems(smf, SOLARIS) == ["task 1: on SMF enabling a service starts it, so enabled and state must agree"]
    assert preflight.playbook_problems(smf, LINUX) == [
        "task 1: 'svc:/system/cron:default' is an SMF FMRI; on this host services are systemd units, such as sshd.service",
        "task 2: 'network/rsync' is an IPS package name; this host installs with dnf"]


def test_preflight_leaves_a_guarded_task_to_the_run() -> None:
    """A playbook for two kinds of host guards its Linux-only tasks with `when`.
    Such a task may never run on the Solaris host, so it must not get the whole
    host refused; if it does run there, the task itself still refuses."""
    mixed = {"tasks": [
        {"name": "group", "group": {"name": "ops"}, "when": "host.kind == 'linux'"},
        {"name": "never", "sysctl": {"name": "net.ipv4.ip_forward", "value": 0}, "when": False},
        {"name": "svc", "service": {"name": "cron.service", "state": "started"}, "when": "{{ linux }}"},
        {"name": "smf", "service": {"name": CRON, "state": "started"}}]}
    assert preflight.playbook_problems(mixed, SOLARIS) == []
    mixed["tasks"].append({"name": "bare", "user": {"name": "ops"}})
    assert preflight.playbook_problems(mixed, SOLARIS) == ["bare: user is Linux only and has no form on Solaris 11.4"]


def test_the_copy_goes_by_tar_only_where_that_has_been_run() -> None:
    assert ladders.sync_method(SOLARIS) == "rsync", "a Solaris host with rsync keeps rsync"
    assert ladders.sync_method(SOLARIS_NO_RSYNC) == "tar" and ladders.sync_method(dict(OMNIOS, has_rsync="no")) == "tar"
    assert ladders.sync_method(AIX) == "rsync", "AIX is not wired: nothing has run there"
    assert ladders.sync_method(dict(LINUX, os_id="alpine", init="openrc", has_rsync="no")) == "rsync"
    assert ladders.sync_method(None) == "rsync" and ladders.sync_method({}) == "rsync"
    # digest is core on SunOS; the ladder asks it first there and nowhere else.
    assert ladders.checksum(SOLARIS, "/etc/hosts").command == "digest -a sha256 /etc/hosts"
    assert ladders.checksum(LINUX, "/etc/hosts").tool == "sha256sum"


# ---------------------------------------------------------------------------
# tar copy: the real thing, through a local shell instead of ssh
# ---------------------------------------------------------------------------
@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "conf.d").mkdir(parents=True)
    (src / "role").write_text("core\n")
    (src / "conf.d" / "app.conf").write_text("workers = 4\n")
    (src / "conf.d" / "app.conf").chmod(0o640)
    (src / "notes.bak").write_text("scratch\n")
    (src / "a name with spaces").write_text("x\n")
    (src / "current.conf").symlink_to("conf.d/app.conf")
    return src


def wrap_with(shell: str):
    return lambda script: [shell, "-c", script]


@pytest.mark.parametrize("shell", SHELLS)
def test_tar_copy_sends_only_what_differs_and_proves_it(tree: Path, tmp_path: Path, shell: str) -> None:
    dest = tmp_path / "far" / "etc"
    listing = tarcopy.list_local(str(tree) + "/", ["*.bak"])
    assert sorted(e.rel for e in listing.entries) == ["a name with spaces", "conf.d", "conf.d/app.conf", "current.conf", "role"]
    first = tarcopy.copy(listing, str(dest), wrap_with(shell))
    assert (first.sent, first.checked) == (5, 5) and first.tool in ("sha256sum", "sha256", "digest", "openssl")
    assert (dest / "role").read_text() == "core\n" and not (dest / "notes.bak").exists()
    assert os.readlink(dest / "current.conf") == "conf.d/app.conf"
    assert oct((dest / "conf.d" / "app.conf").stat().st_mode & 0o777) == "0o640"
    assert tarcopy.copy(listing, str(dest), wrap_with(shell)).sent == 0, "a second copy sends nothing"
    # Someone edits one file on the host. Only that file goes back.
    (dest / "conf.d" / "app.conf").write_text("workers = 99\n")
    again = tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(dest), wrap_with(shell))
    assert again.sent == 1 and (dest / "conf.d" / "app.conf").read_text() == "workers = 4\n"
    # A file the copy did not send is never removed.
    (dest / "local-only").write_text("keep\n")
    assert tarcopy.copy(listing, str(dest), wrap_with(shell)).sent == 0 and (dest / "local-only").exists()
    # rsync's rule for the source: no trailing slash copies the directory itself.
    whole = tarcopy.copy(tarcopy.list_local(str(tree)), str(tmp_path / "whole"), wrap_with(shell))
    assert whole.sent == 7 and (tmp_path / "whole" / "src" / "role").read_text() == "core\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_tar_copy_of_one_file_follows_rsync_naming(tree: Path, tmp_path: Path, shell: str) -> None:
    one = tarcopy.list_local(str(tree / "role"))
    assert one.single and [e.rel for e in one.entries] == ["role"]
    (tmp_path / "d").mkdir()
    assert tarcopy.copy(one, str(tmp_path / "d"), wrap_with(shell)).sent == 1 and (tmp_path / "d" / "role").exists()
    assert tarcopy.copy(one, str(tmp_path / "new" / "motd"), wrap_with(shell)).sent == 1
    assert (tmp_path / "new" / "motd").read_text() == "core\n", "a path that is not a directory names the file"
    assert tarcopy.copy(one, str(tmp_path / "new" / "motd"), wrap_with(shell)).sent == 0
    assert tarcopy.copy(one, str(tmp_path / "made") + "/", wrap_with(shell)).sent == 1 and (tmp_path / "made" / "role").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_a_link_to_a_directory_is_copied_as_the_link_it_is(tree: Path, tmp_path: Path, shell: str) -> None:
    """rsync -a sends a symbolic link as a link. Named without a trailing slash,
    a link to a directory is one item, and a dest that is not a directory names it."""
    link = tmp_path / "live"
    link.symlink_to(tree / "conf.d")
    one = tarcopy.list_local(str(link))
    assert one.single and [(e.rel, e.kind) for e in one.entries] == [("live", "L")]
    dest = tmp_path / "far" / "current"
    assert tarcopy.copy(one, str(dest), wrap_with(shell)).sent == 1
    assert dest.is_symlink() and os.readlink(dest) == str(tree / "conf.d")
    assert tarcopy.copy(one, str(dest), wrap_with(shell)).sent == 0
    # With the slash it is the directory's contents, as with rsync.
    inside = tarcopy.list_local(str(link) + "/")
    assert not inside.single and [e.rel for e in inside.entries] == ["app.conf"]


def test_tar_copy_refuses_instead_of_guessing(tree: Path, tmp_path: Path) -> None:
    dest = tmp_path / "far"
    (dest / "role").mkdir(parents=True)
    with pytest.raises(tarcopy.CopyError, match="is a directory on the host and a file here"):
        tarcopy.copy(tarcopy.list_local(str(tree) + "/"), str(dest), wrap_with("sh"))
    assert not (dest / "conf.d").exists(), "nothing was sent"
    (tmp_path / "afile").write_text("x")
    with pytest.raises(tarcopy.CopyError, match="exists on this host and is not a directory"):
        tarcopy.copy(tarcopy.list_local(str(tree) + "/"), str(tmp_path / "afile"), wrap_with("sh"))
    with pytest.raises(tarcopy.CopyError, match="does not exist on the control node"):
        tarcopy.list_local(str(tmp_path / "nope") + "/")
    with pytest.raises(tarcopy.CopyError, match="nothing to copy"):
        tarcopy.list_local(str(tree) + "/", ["*"])
    (tree / "bad\tname").write_text("x")
    with pytest.raises(tarcopy.CopyError, match="control characters"):
        tarcopy.list_local(str(tree) + "/")
    (tree / "bad\tname").unlink()
    # A host with no SHA-256 tool cannot be compared, so nothing is sent.
    empty = tmp_path / "emptybin"
    empty.mkdir()
    for tool in ("sh", "uname", "cat", "dirname", "mkdir", "ls", "sed", "cut", "tar"):
        (empty / tool).symlink_to(shutil.which(tool))
    with pytest.raises(tarcopy.CopyError, match="no SHA-256 tool on this host"):
        tarcopy.copy(tarcopy.list_local(str(tree) + "/"), str(tmp_path / "blind"),
                     lambda script: ["env", "-i", "PATH=%s" % empty, str(empty / "sh"), "-c", script])
    assert not (tmp_path / "blind").exists()


def test_the_tar_stream_is_plain_ustar_with_no_owner_to_restore(tree: Path, tmp_path: Path) -> None:
    """What reaches the host's tar: ustar, uid 0, no names. Solaris tar reads
    that, and `tar xpof -` gives the files to whoever unpacks them."""
    def wrap(script: str) -> list[str]:
        if "tar xpof -" in script:
            return ["sh", "-c", "cat > %s" % (tmp_path / "stream.tar")]
        return ["sh", "-c", script]

    with pytest.raises(tarcopy.CopyError, match="still differ on the host"):
        tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(tmp_path / "far"), wrap)
    seen = {}
    assert (tmp_path / "stream.tar").read_bytes()[257:265] == b"ustar\x0000", "POSIX ustar, not GNU and not pax"
    with tarfile.open(tmp_path / "stream.tar") as archive:
        for member in archive:
            assert member.pax_headers == {}
            seen[member.name] = (member.uid, member.gid, member.uname, member.gname)
    assert set(seen) == {"a name with spaces", "conf.d", "conf.d/app.conf", "current.conf", "role"}
    assert set(seen.values()) == {(0, 0, "", "")}
    assert "tar xpof -" in tarcopy._UNPACK and "--" not in tarcopy._UNPACK, "no GNU-only flag reaches the host's tar"


def test_tar_copy_packs_a_hard_link_whole_and_needs_an_absolute_dest(tree: Path, tmp_path: Path) -> None:
    os.link(tree / "role", tree / "role.again")
    dest = tmp_path / "far"
    assert tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(dest), wrap_with("sh")).sent == 6
    # Only the second link differs now. It must arrive as a file, not as a link to a member that was not sent.
    (dest / "role.again").write_text("stale\n")
    assert tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(dest), wrap_with("sh")).sent == 1
    assert (dest / "role.again").read_text() == "core\n"
    with pytest.raises(tarcopy.CopyError, match="must be an absolute path"):
        tarcopy.copy(tarcopy.list_local(str(tree) + "/"), "relative/dest", wrap_with("sh"))
    # A name that begins with a dash is a name, never an option to ls.
    (tree / "-l").symlink_to("role")
    assert tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(dest), wrap_with("sh")).sent == 1
    assert tarcopy.copy(tarcopy.list_local(str(tree) + "/", ["*.bak"]), str(dest), wrap_with("sh")).sent == 0


def test_fetch_brings_one_file_back_through_cat(tree: Path, tmp_path: Path) -> None:
    written, size = tarcopy.fetch_file(wrap_with("sh"), str(tree / "role"), str(tmp_path / "back" / "role"))
    assert Path(written).read_bytes() == b"core\n" and size == 5
    written, _ = tarcopy.fetch_file(wrap_with("sh"), str(tree / "role"), str(tmp_path / "back") + "/")
    assert written == str(tmp_path / "back" / "role")
    with pytest.raises(tarcopy.CopyError, match="fetching a directory needs rsync on the host"):
        tarcopy.fetch_file(wrap_with("sh"), str(tree / "conf.d"), str(tmp_path / "back" / "d"))


def test_a_fetched_file_is_never_world_readable(tree: Path, tmp_path: Path) -> None:
    """cat carries no mode. Whatever the local umask, and whatever was there
    before, the file arrives 0600 and no partial file is left behind."""
    secret = tree / "key.pem"
    secret.write_text("PRIVATE\n")
    secret.chmod(0o600)
    target = tmp_path / "back" / "key.pem"
    old_umask = os.umask(0o022)
    try:
        tarcopy.fetch_file(wrap_with("sh"), str(secret), str(target))
        assert oct(target.stat().st_mode & 0o777) == "0o600"
        target.chmod(0o644)   # an existing, looser file is replaced, not written through
        tarcopy.fetch_file(wrap_with("sh"), str(secret), str(target))
        assert oct(target.stat().st_mode & 0o777) == "0o600" and target.read_text() == "PRIVATE\n"
    finally:
        os.umask(old_umask)
    assert [p.name for p in target.parent.iterdir()] == ["key.pem"]


def test_sha256_is_the_same_number_here_and_on_the_host(tmp_path: Path) -> None:
    """The comparison the tar copy rests on: hashlib here, sm_sum there."""
    target = tmp_path / "a file.conf"
    target.write_bytes(b"PermitRootLogin no\n")
    script = ladders.SUM_FUNCTION + 'sm_sum "$1"\n'
    for shell in SHELLS:
        out = subprocess.run([shell, "-c", script, "x", str(target)], capture_output=True, text=True).stdout.strip()
        assert out == hashlib.sha256(target.read_bytes()).hexdigest() == tarcopy._sha256(str(target))


# ---------------------------------------------------------------------------
# the runner: what a postcard changes, and what it does not
# ---------------------------------------------------------------------------
def runner_for(facts: dict | None) -> tuple[Runner, object]:
    inv = Inventory.from_dict({"defaults": {"user": "mule"}, "hosts": {"sol114": {"address": "10.0.0.5"}}})
    runner = Runner({"name": "p", "hosts": "all", "tasks": []}, "p.yml", inventory=inv)
    if facts is not None:
        runner.facts = {"sol114": facts}
    return runner, inv.hosts["sol114"]


def test_a_postcard_picks_the_shell_and_no_postcard_changes_nothing() -> None:
    runner, host = runner_for(None)
    assert runner.remote_argv(host, "true", False)[-1] == "bash -c true"
    runner, host = runner_for(SOLARIS)
    assert runner.remote_argv(host, "true", True)[-1] == "sudo -n bash -c true", "Solaris 11.4 ships bash"
    runner, host = runner_for(dict(SOLARIS, has_bash="no"))
    assert runner.remote_argv(host, "true", True)[-1] == "sudo -n sh -c true"


def test_dry_run_says_which_way_the_copy_will_go(capsys, monkeypatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    body = {"src": "./files/", "dest": "/etc/app"}
    runner, host = runner_for(SOLARIS)
    assert runner.task_sync(body, {}, {}, host, None, True, "copy", Sink()) == (0, "planned")
    assert "rsync -a" in capsys.readouterr().out
    runner, host = runner_for(SOLARIS_NO_RSYNC)
    assert runner.task_sync(body, {}, {}, host, None, True, "copy", Sink()) == (0, "planned")
    out = capsys.readouterr().out
    assert "tar copy ./files/ -> sol114:/etc/app  (the census shows no rsync on this host)" in out
    assert "sudo -n bash -c" in out and "tar xpof -" in out and "rsync -a" not in out
    # delete never goes by tar, even if the pre-flight check was bypassed.
    assert runner.task_sync(dict(body, delete=True), {}, {}, host, None, True, "copy", Sink()) == (1, "failed")
    assert "the tar copy never removes a file" in capsys.readouterr().out
    assert runner.task_fetch({"src": "/etc/motd", "dest": "./motd"}, {}, {}, host, None, False, "fetch", Sink()) == (0, "planned")
    assert "fetch sol114:/etc/motd -> ./motd through:" in capsys.readouterr().out


def test_a_missing_rsync_on_the_host_gets_a_hint_not_a_guess(capsys, monkeypatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    runner, host = runner_for(None)
    runner._no_rsync_hint(Sink(), host, "bash: line 1: rsync: command not found\nrsync error: remote command not found (code 127)")
    assert "sol114 has no rsync. Take a census" in capsys.readouterr().out
    runner._no_rsync_hint(Sink(), host, "Permission denied (publickey).")
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# census and the tier table
# ---------------------------------------------------------------------------
def test_tiers_tell_solaris_from_illumos_and_claim_only_what_ran() -> None:
    assert platforms.platform_for(SOLARIS) is platforms.SOLARIS and platforms.platform_for(OMNIOS) is platforms.ILLUMOS
    assert platforms.SOLARIS.tier == platforms.ILLUMOS.tier == platforms.LIMITED
    assert platforms.is_sunos(SOLARIS) and platforms.is_sunos(OMNIOS) and not platforms.is_sunos(LINUX) and not platforms.is_sunos(AIX)
    for platform in (platforms.SOLARIS, platforms.ILLUMOS):
        yes = [verb for verb, status in platform.verbs if status == platforms.YES]
        assert yes == ["census", "shell", "copy", "file / line", "service", "package"]
        assert platform.verb("user / group") == platforms.REFUSED
    assert platforms.in_plan(SOLARIS) == (True, "") and platforms.in_plan(OMNIOS) == (True, "")
    assert platforms.in_plan(dict(SOLARIS, os_version="11.3")) == (False, "Solaris 11.3 is not tested (11.4 only)")
    assert platforms.in_plan(dict(OMNIOS, os_id="openindiana")) == (False, "openindiana is illumos but not tested (OmniOS only)")
    assert preflight.verbs_refused(SOLARIS) == ["user / group"] and preflight.verbs_refused(LINUX) == []
    assert census.family_of(SOLARIS) == "solaris" and census.family_of(OMNIOS) == "illumos"


def test_census_script_reads_a_sunos_box_the_way_the_real_ones_answered(tmp_path: Path) -> None:
    """Stand-ins that answer as Solaris 11.4.90 does: uname -m is the hardware
    class, getconf has no NPROCESSORS_ONLN, digest and sha256sum both exist."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stubs = {
        "uname": '#!/bin/sh\ncase "$1" in -s) echo SunOS ;; -r) echo 5.11 ;; -m) echo i86pc ;; -n) echo solaris ;; '
                 '-v) echo 11.4.90.212.0 ;; esac\n',
        "isainfo": '#!/bin/sh\n[ "$1" = -n ] && echo amd64\n',
        "getconf": '#!/bin/sh\necho "getconf: Invalid argument ($1)" >&2\nexit 1\n',
        "psrinfo": '#!/bin/sh\necho "0       on-line   since 12/21/2026 04:23:00"\necho "1       on-line   since 12/21/2026 04:23:00"\n',
        "digest": "#!/bin/sh\nexit 0\n", "svcs": "#!/bin/sh\nexit 0\n", "svcadm": "#!/bin/sh\nexit 0\n",
        "pkg": "#!/bin/sh\nexit 0\n", "zonename": "#!/bin/sh\necho z1\n",
    }
    for name, body in stubs.items():
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    proc = subprocess.run(["sh", "-s"], input=census.script_text(), capture_output=True, text=True,
                          env={"PATH": "%s:/usr/bin:/bin" % bindir})
    facts = census.parse_facts(proc.stdout)
    assert facts["census_end"] == "1" and facts["kernel"] == "SunOS"
    assert facts["arch"] == "amd64", "isainfo -n, not the i86pc that uname -m prints"
    if not Path("/proc/cpuinfo").exists():   # this machine's /proc answers first where there is one
        assert facts["nproc"] == "2", "psrinfo, because Solaris getconf has no NPROCESSORS_ONLN"
    assert facts["checksum_tool"] == "digest", "digest is asked first on a SunOS kernel, sha256sum or not"
    assert facts["has_svcs"] == "yes" and facts["has_pkg"] == "yes" and facts["zone"] == "z1"
    assert "os_build" in facts


# ---------------------------------------------------------------------------
# a run, end to end, with postcards that say Solaris
# ---------------------------------------------------------------------------
@pytest.fixture()
def project(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / ".shiftmule").mkdir()
    (tmp_path / "inventory.yml").write_text(
        "defaults: {user: mule}\nhosts:\n  app01: {}\n  sol114: {}\n  sol114z1: {}\n", encoding="utf-8")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.chdir(tmp_path)
    cards = [{"host": name, "address": name, "ok": True, "taken_at": "2099-01-01T00:00:00Z", "facts": facts,
              "family": census.family_of(facts), "tier": platforms.platform_for(facts).tier, "clock_skew_sec": 0, "uek": False}
             for name, facts in (("app01", LINUX), ("sol114", SOLARIS), ("sol114z1", SOLARIS_NO_RSYNC))]
    census.store(cards, ".", "20990101T000000Z")
    return tmp_path


def test_census_records_the_limited_tier(project: Path) -> None:
    rows = (project / ".shiftmule/census/census-20990101T000000Z.csv").read_text().splitlines()
    tier, family = rows[0].split(",").index("tier"), rows[0].split(",").index("family")
    assert [(r.split(",")[tier], r.split(",")[family]) for r in rows[1:]] == [
        ("supported", "rhel"), ("limited", "solaris"), ("limited", "solaris")]


def test_a_linux_playbook_skips_the_solaris_hosts_and_plans_the_rest(project: Path, capsys) -> None:
    (project / "linux.yml").write_text(textwrap.dedent("""\
        name: linux
        hosts: all
        tasks:
          - name: ops group
            group: {name: ops}
          - name: mirror
            sync: {src: ./files/, dest: /etc/app, delete: true}
        """), encoding="utf-8")
    assert pb_cmd.run_playbook("linux.yml") == 0, "a dry run: two hosts are skipped, one is planned"
    out = capsys.readouterr().out
    assert "Platform — what each host's census says about this playbook" in out
    assert "sol114: ops group: group is Linux only and has no form on Solaris 11.4" in out
    assert "sol114z1: mirror: delete: true needs rsync on the host" in out
    assert "skipped — ops group: group is Linux only and has no form on Solaris 11.4. Nothing was run on this host." in out
    assert "(and 1 more). Nothing was run on this host." in out
    assert "2 host(s) skipped by the platform check; the others ran." in out
    assert "app01            planned" in out
    assert pb_cmd.run_playbook("linux.yml", limit="sol114", strict_contract=True) == pb_cmd.EX_CONTRACT
    assert pb_cmd.run_playbook("linux.yml", limit="sol114,sol114z1") == pb_cmd.EX_CONTRACT, "every host skipped is not a success"
