"""The Unix-plan framework: platform tiers and the checksum / copy ladders.

Everything here runs against stub tools on this machine. Solaris 11.4 and
illumos are proved on real kernels by ``lab/sunos`` and covered beside it in
``test_python_sunos.py``. AIX is still a stub, and these tests keep it one.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

from shiftmule.commands import playbook as pb_cmd
from shiftmule.commands import yard as yard_cmd
from shiftmule.yard import census, ladders, platforms

LINUX = {"kernel": "Linux", "os_id": "ol", "os_version": "9.4", "init": "systemd", "checksum_tool": "sha256sum",
         "service_tool": "systemctl", "has_sha256sum": "yes", "has_rsync": "yes", "has_tar": "yes", "has_openssl": "yes"}
ALPINE = {"kernel": "Linux", "os_id": "alpine", "os_version": "3.20", "init": "openrc", "checksum_tool": "sha256sum",
          "service_tool": "openrc", "has_sha256sum": "yes", "has_rsync": "no", "has_tar": "yes"}
SOLARIS = {"kernel": "SunOS", "os_id": "solaris", "os_version": "11.4", "init": "smf", "checksum_tool": "digest",
           "service_tool": "svcs", "has_digest": "yes", "has_openssl": "yes", "has_rsync": "no", "has_tar": "yes",
           "has_sha256sum": "no", "has_cksum": "yes"}
AIX = {"kernel": "AIX", "os_id": "aix", "os_version": "7300-02-02-2420", "init": "src", "checksum_tool": "cksum",
       "service_tool": "lssrc", "has_cksum": "yes", "has_openssl": "yes", "has_rsync": "no", "has_tar": "yes",
       "has_sha256sum": "no"}


def test_tiers_say_what_is_supported_and_what_is_only_read() -> None:
    assert platforms.platform_for(LINUX) is platforms.LINUX_GNU and platforms.LINUX_GNU.tier == platforms.SUPPORTED
    assert platforms.platform_for(SOLARIS) is platforms.SOLARIS and platforms.SOLARIS.tier == platforms.LIMITED
    assert platforms.platform_for(AIX) is platforms.AIX and platforms.AIX.tier == platforms.CENSUS_ONLY
    # Linux without systemd and anything unrecognised: not claimed.
    assert platforms.platform_for(ALPINE) is platforms.OTHER and platforms.OTHER.tier == platforms.UNTESTED
    assert platforms.platform_for({}) is platforms.OTHER and platforms.platform_for(None) is platforms.OTHER
    # Solaris with no os-release is still Solaris.
    assert platforms.platform_for({"kernel": "SunOS", "os_id": "unknown"}) is platforms.SOLARIS


def test_no_stub_platform_claims_a_verb_it_cannot_do() -> None:
    for stub in (platforms.AIX,):
        assert stub.verb("census") == platforms.YES
        claimed = [verb for verb, status in stub.verbs if status == platforms.YES and verb != "census"]
        assert claimed == [], "%s claims %s without a real machine behind it" % (stub.label, claimed)
        assert stub.verb("service") == platforms.READ_ONLY and stub.verb("package") == platforms.NO
        assert any(note.startswith("Stub: never run against a real") for note in stub.notes)
    assert all(status == platforms.YES for _, status in platforms.LINUX_GNU.verbs)


def test_the_plan_covers_solaris_11_and_aix_72_73_only() -> None:
    assert platforms.aix_level("7200-05-03-2148") == (7, 2, 5)
    assert platforms.aix_level("7300-02-02-2420") == (7, 3, 2)
    assert platforms.aix_level("garbage") is None
    assert platforms.in_plan(SOLARIS) == (True, "")
    assert platforms.in_plan(dict(SOLARIS, os_version="5.11")) == (False, "Solaris 5.11 is not tested (11.4 only)")
    assert platforms.in_plan(AIX) == (True, "")
    assert platforms.in_plan(dict(AIX, os_version="7200-05-03-2148")) == (True, "")
    assert platforms.in_plan(LINUX) == (True, "")
    assert "not tested" in platforms.in_plan(dict(SOLARIS, os_version="5.10"))[1]
    assert "outside the plan" in platforms.in_plan(dict(AIX, os_version="7100-05-09-2148"))[1]
    assert "outside the plan" in platforms.in_plan(dict(AIX, os_version="unknown"))[1]


def test_checksum_ladder_picks_the_first_tool_the_host_has() -> None:
    assert ladders.checksum(LINUX, "/etc/hosts").command == "sha256sum -- /etc/hosts"
    assert ladders.checksum(SOLARIS, "/etc/hosts").command == "digest -a sha256 /etc/hosts"
    assert ladders.checksum(AIX, "/etc/hosts").command == "cksum -h SHA256 /etc/hosts"
    assert ladders.checksum({"has_sha256": "yes"}, "/etc/hosts").command == "sha256 -q /etc/hosts"
    # cksum -h arrived in AIX 7.2 TL2: an older box, and any non-AIX cksum, falls through to openssl.
    assert ladders.checksum(dict(AIX, os_version="7200-01-06-2038"), "/f").tool == "openssl"
    assert ladders.checksum(dict(AIX, os_version="7200-02-01-1731"), "/f").tool == "cksum"
    assert ladders.checksum({"kernel": "Linux", "has_cksum": "yes", "has_openssl": "yes"}, "/f").tool == "openssl"
    with pytest.raises(ladders.LadderError):
        ladders.checksum({"has_cksum": "yes"}, "/f")
    # A path is data, never shell.
    assert ladders.checksum(LINUX, "/tmp/a b; rm -rf /").command == "sha256sum -- '/tmp/a b; rm -rf /'"


def test_checksum_output_is_read_whatever_its_shape() -> None:
    digest = hashlib.sha256(b"x").hexdigest()
    for line in (digest + "  /etc/hosts\n", digest + "\n", "SHA256(/etc/hosts)= %s\n" % digest,
                 "SHA2-256(/etc/hosts)= %s\n" % digest.upper(), "%s 1 /etc/hosts\n" % digest):
        assert ladders.parse_checksum(line) == digest
    assert ladders.parse_checksum("cksum: illegal option -- h\n") is None
    assert ladders.parse_checksum(digest + "ab\n") is None, "a longer hex run is not a SHA-256"


def test_every_rung_agrees_when_run_against_stub_tools(tmp_path: Path) -> None:
    """Run each built command for real. digest and AIX cksum are stubs that
    print what those tools print; sha256sum and openssl are the real ones."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "digest").write_text('#!/bin/sh\n[ "$1" = -a ] && [ "$2" = sha256 ] || exit 2\n'
                                   'sha256sum -- "$3" | cut -d" " -f1\n', encoding="utf-8")
    (bindir / "cksum").write_text('#!/bin/sh\n[ "$1" = -h ] && [ "$2" = SHA256 ] || { echo "cksum: illegal option" >&2; exit 2; }\n'
                                  'printf "%s %s\\n" "$(sha256sum -- "$3" | cut -d" " -f1)" "$3"\n', encoding="utf-8")
    for tool in ("digest", "cksum"):
        (bindir / tool).chmod(0o755)
    target = tmp_path / "a file with spaces.conf"
    target.write_bytes(b"PermitRootLogin no\n")
    want = hashlib.sha256(target.read_bytes()).hexdigest()
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}")
    hosts = [LINUX, SOLARIS, AIX]
    if subprocess.run(["sh", "-c", "command -v openssl"], capture_output=True).returncode == 0:
        hosts.append({"has_openssl": "yes"})
    for facts in hosts:
        rung = ladders.checksum(facts, str(target))
        proc = subprocess.run(["sh", "-c", rung.command], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, "%s: %s" % (rung.tool, proc.stderr)
        assert ladders.parse_checksum(proc.stdout) == want, "%s printed %r" % (rung.tool, proc.stdout)


def test_copy_ladder_and_a_tar_copy_through_a_pipe(tmp_path: Path) -> None:
    assert ladders.copy_method(LINUX) == "rsync"
    assert ladders.copy_method(SOLARIS) == "tar" and ladders.copy_method(AIX) == "tar"
    with pytest.raises(ladders.LadderError):
        ladders.copy_method({"has_rsync": "no", "has_tar": "no"})
    src, dest = tmp_path / "src", tmp_path / "far" / "dest"
    (src / "conf.d").mkdir(parents=True)
    (src / "role").write_text("core\n")
    (src / "conf.d" / "a.conf").write_text("a=1\n")
    local, remote = ladders.tar_copy(str(src), str(dest))
    assert local == ["tar", "cf", "-", "-C", str(src), "."]
    # No GNU-only flag may appear on either side: Solaris and AIX tar must take it.
    assert not [flag for flag in local + remote.split() if flag.startswith("--")]
    packed = subprocess.run(local, capture_output=True, check=True)
    subprocess.run(["sh", "-c", remote], input=packed.stdout, check=True)
    assert (dest / "role").read_text() == "core\n" and (dest / "conf.d" / "a.conf").read_text() == "a=1\n"
    for bad in ("/tmp/a b", "-rf", "/tmp/$(id)", "/tmp/a;b"):
        with pytest.raises(ladders.LadderError):
            ladders.tar_copy(str(src), bad)


def test_a_unit_name_is_not_an_fmri_or_a_subsystem() -> None:
    assert ladders.service_name_problem(LINUX, "sshd.service") is None
    assert "FMRI with a colon" in ladders.service_name_problem(SOLARIS, "sshd")
    assert ladders.service_name_problem(SOLARIS, "network/ssh:default") is None
    assert ladders.service_name_problem(SOLARIS, "svc:/network/ssh:default") is None
    assert "SRC subsystems" in ladders.service_name_problem(AIX, "sshd.service")
    assert ladders.service_name_problem(AIX, "sshd") is None


def test_ladders_are_wired_in_for_sunos_and_nowhere_else() -> None:
    """The plan: select and build first, wire in only after a real machine.
    Solaris 11.4 and illumos have had theirs (lab/sunos). AIX has not: if this
    fails, an AIX path reached a task and the docs must change with it."""
    src = Path(__file__).resolve().parents[1] / "src" / "shiftmule"
    imports = re.compile(r"^\s*(from\s+\S*ladders\s+import\s+(?P<names>[^\n]+)|import\s+\S*ladders)", re.M)
    users = {}
    for path in src.rglob("*.py"):
        match = imports.search(path.read_text(encoding="utf-8"))
        if path.name != "ladders.py" and match:
            users[str(path.relative_to(src))] = sorted(n.strip() for n in (match.group("names") or "*").split(","))
    assert users == {"playbook/engine.py": ["sync_method"], "playbook/tarcopy.py": ["SUM_FUNCTION"],
                     "yard/preflight.py": ["service_name_problem", "sync_method"]}
    # What they import cannot take an AIX host down the tar road: that needs the
    # preview switch, which is off. And AIX's cksum is reached on AIX alone.
    assert platforms.aix_preview() is False and ladders.sync_method(AIX) == "rsync"
    rung = [line for line in ladders.SUM_FUNCTION.splitlines() if "cksum" in line]
    assert len(rung) == 1 and rung[0].startswith('elif [ "$(uname -s 2>/dev/null)" = AIX ] && cksum -h SHA256')


@pytest.fixture()
def project(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / ".shiftmule").mkdir()
    (tmp_path / "inventory.yml").write_text(
        "defaults: {user: ops}\nhosts:\n  app01: {}\n  sol01: {}\n  aix01: {}\n  aix71: {}\n", encoding="utf-8")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.chdir(tmp_path)
    cards = []
    for name, facts in (("app01", LINUX), ("sol01", SOLARIS), ("aix01", AIX), ("aix71", dict(AIX, os_version="7100-05-09-2148"))):
        cards.append({"host": name, "address": name, "ok": True, "taken_at": "2099-01-01T00:00:00Z", "facts": facts,
                      "family": census.family_of(facts), "tier": platforms.platform_for(facts).tier,
                      "clock_skew_sec": 0, "uek": False})
    census.store(cards, ".", "20990101T000000Z")
    return tmp_path


def test_census_records_the_tier(project: Path) -> None:
    rows = (project / ".shiftmule/census/census-20990101T000000Z.csv").read_text().splitlines()
    tier = rows[0].split(",").index("tier")
    assert [r.split(",")[tier] for r in rows[1:]] == ["supported", "limited", "census-only", "census-only"]


def test_yard_platforms_prints_the_table_and_where_each_host_sits(project: Path, capsys) -> None:
    assert yard_cmd.run_platforms() == 0
    out = capsys.readouterr().out
    assert "Run on Oracle Solaris 11.4.90 (CBE), x86_64" in out and "Stub: never run against a real AIX LPAR." in out
    lines = {line.split()[0]: line for line in out.splitlines() if line.strip().startswith(("app01", "sol01", "aix01", "aix71"))}
    assert "supported" in lines["app01"] and "limited" in lines["sol01"] and "census-only" in lines["aix01"]
    assert "outside the plan (7.2 and 7.3 only)" in lines["aix71"]


def test_apply_warns_about_a_census_only_host_but_changes_nothing_else(project: Path, capsys, monkeypatch) -> None:
    stubs = project / "stubs"
    stubs.mkdir()
    (stubs / "ssh").write_text(textwrap.dedent("""\
        #!/usr/bin/env bash
        while [ $# -gt 0 ] && [ "$1" != "--" ]; do shift; done
        shift
        exec sh -c "$*"
        """), encoding="utf-8")
    (stubs / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
    (project / "plain.yml").write_text("name: plain\nhosts: app01,aix01,sol01\ntasks:\n  - name: say\n    shell: echo hi\n", encoding="utf-8")
    assert pb_cmd.run_playbook("plain.yml") == 0
    assert "only reads such a host" not in capsys.readouterr().out, "a dry run stays quiet"
    assert pb_cmd.run_playbook("plain.yml", apply_mode=True) == 0, "a warning is not a gate"
    out = capsys.readouterr().out
    assert "aix01 is aix 7300-02-02-2420: ShiftMule only reads such a host in this release" in out
    assert "app01 is" not in out and "sol01 is" not in out, "Solaris 11.4 is no longer census-only"
