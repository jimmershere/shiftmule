"""Yard: census, contract, change stamp and evidence pack.

Six fake hosts share this machine. Each has a private root and a private PATH,
and the ssh stub runs the remote command under ``/bin/sh`` with that PATH, so
the census script really runs and ``command -v`` really answers per host. These
are parser and contract fixtures: they are not Oracle Linux, Solaris or AIX.

Covers the four things the change must hold: the gate (a refused apply touches
nothing), the skip (a host missing a tool is named and passed over), the canary
(task output never reaches the ledger or the pack) and the chain (the ledger
still verifies, and tampering is caught).
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import textwrap
from pathlib import Path

import pytest

from shiftmule import ledger
from shiftmule.change import ChangePolicy, PolicyError, change_problem, load_change_policy
from shiftmule.commands import audit as audit_cmd
from shiftmule.commands import playbook as pb_cmd
from shiftmule.commands import yard as yard_cmd
from shiftmule.playbook.engine import EX_CONTRACT, lint_playbook
from shiftmule.playbook.inventory import Inventory
from shiftmule.yard import census, contract
from shiftmule.yard import pack as pack_mod

CANARY = "CANARY-7f3a91-do-not-store"
CHANGE = "CHG-10482"
NEEDS = ["rsync", "sha256sum", "systemctl"]
BASE_TOOLS = ("sh", "bash", "sed", "awk", "head", "tr", "df", "grep", "date", "cat", "mkdir", "getconf", "env")

# name -> (os-release text or None, fake tools, real tools, uname overrides, extra fixture files)
FLEET = {
    "web01": ('ID=ubuntu\nVERSION_ID="24.04"\nID_LIKE=debian\n', ("rsync", "sha256sum", "systemctl", "apt-get"), (), {}, {}),
    "app01": ('ID="ol"\nVERSION_ID="9.4"\nID_LIKE="fedora"\n', ("rsync", "sha256sum", "systemctl", "dnf", "yum"), (),
              {"-r": "5.15.0-205.149.5.1.el9uek.x86_64"}, {"etc/selinux/config": "SELINUX=enforcing\n"}),
    "app05": ('ID="ol"\nVERSION_ID="8.9"\nID_LIKE="fedora"\n', ("rsync", "sha256sum", "systemctl", "dnf", "yum"), (),
              {"-r": "5.4.17-2136.330.7.1.el8uek.x86_64"}, {"etc/selinux/config": "SELINUX=enforcing\n"}),
    "edge01": ("ID=alpine\nVERSION_ID=3.20\n", ("rsync", "sha256sum", "rc-service", "apk"), (), {}, {}),
    "sol01": (None, ("digest", "svcs", "svcadm", "pkg"), (), {"-s": "SunOS", "-r": "5.11"}, {"etc/zone": "global\n"}),
    "aix01": (None, ("oslevel", "lssrc", "startsrc", "installp"), ("cksum",), {"-s": "AIX"}, {"etc/lpar": "prodcore7\n"}),
}
EXPECT_PASS = ("web01", "app01", "app05")
EXPECT_REFUSED = {"edge01": ("systemctl",), "sol01": tuple(NEEDS), "aix01": tuple(NEEDS)}


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + textwrap.dedent(body), encoding="utf-8")
    path.chmod(0o755)


def _build_host(fleet: Path, name: str) -> None:
    release, fakes, reals, uname, files = FLEET[name]
    root, bindir = fleet / name / "root", fleet / name / "bin"
    (root / "etc").mkdir(parents=True)
    (root / "proc").mkdir()
    bindir.mkdir()
    for tool in BASE_TOOLS + reals:
        found = shutil.which(tool)
        assert found, "this test needs %s on the machine running it" % tool
        (bindir / tool).symlink_to(found)
    cases = "".join('    %s) echo "%s" ;;\n' % (flag, value) for flag, value in uname.items())
    _exe(bindir / "uname", 'case "$1" in\n%s    *) exec %s "$@" ;;\nesac\n' % (cases, shutil.which("uname")))
    for tool in fakes:
        _exe(bindir / tool, 'echo "7300-02-02-2420"\n' if tool == "oslevel" else "exit 0\n")
    if release is not None:
        (root / "etc" / "os-release").write_text(release, encoding="utf-8")
    # Three processors in the fixture; the machine running the test has some other number.
    (root / "proc" / "cpuinfo").write_text("processor\t: 0\nprocessor\t: 1\nprocessor\t: 2\n", encoding="utf-8")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture()
def yard(tmp_path: Path, monkeypatch) -> Path:
    """A project directory with six fake hosts behind an ssh stub. Returns the call log."""
    fleet = tmp_path / "fleet"
    fleet.mkdir()
    for name in FLEET:
        _build_host(fleet, name)
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    calls = tmp_path / "calls.log"
    (stubs / "ssh").write_text(textwrap.dedent("""\
        #!/usr/bin/env bash
        target=""
        while [ $# -gt 0 ] && [ "$1" != "--" ]; do target="$1"; shift; done
        shift
        addr="${target#*@}"
        printf '%s\\n' "$addr" >> "$SM_CALLS"
        [ -d "$SM_FLEET/$addr" ] || { echo "ssh: connect to host $addr port 22: Connection refused" >&2; exit 255; }
        export SM_ROOT="$SM_FLEET/$addr/root" PATH="$SM_FLEET/$addr/bin"
        exec /bin/sh -c "$*"
        """), encoding="utf-8")
    (stubs / "ssh").chmod(0o755)
    project = tmp_path / "project"
    (project / ".shiftmule").mkdir(parents=True)
    (project / "inventory.yml").write_text(
        "defaults: {user: ops}\nhosts:\n" + "".join("  %s: {}\n" % name for name in FLEET), encoding="utf-8")
    (project / "baseline.yml").write_text(textwrap.dedent("""\
        name: baseline
        needs: [rsync, sha256sum, systemctl]
        hosts: all
        tasks:
          - name: record the fleet role
            shell: "echo %s; mkdir -p $SM_ROOT/fleet && echo role > $SM_ROOT/fleet/role"
        """ % CANARY), encoding="utf-8")
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SM_FLEET", str(fleet))
    monkeypatch.setenv("SM_CALLS", str(calls))
    monkeypatch.setenv("NO_COLOR", "1")
    for var in ("SHIFTMULE_INVENTORY", "SHIFTMULE_SSH_KEY", "SHIFTMULE_SSH_INSECURE", "SM_ROOT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(project)
    return calls


def _calls(log: Path) -> list[str]:
    return log.read_text().split() if log.exists() else []


def _postcards() -> dict[str, dict]:
    return census.fresh_postcards(".")


def _ledger_text() -> str:
    path = ledger.ledger_path(".")
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _prod_profile(pattern: str = "^CHG-[0-9]{4,}$") -> None:
    profiles = Path(".shiftmule/profiles")
    profiles.mkdir(parents=True, exist_ok=True)
    (profiles / "prod.yaml").write_text(
        'policy:\n  require_change: true\n  change_pattern: "%s"\n' % pattern, encoding="utf-8")


def _tree(base: Path) -> list[str]:
    return sorted(str(p.relative_to(base)) for p in base.rglob("*"))


# ---------------------------------------------------------------------------
# Census
# ---------------------------------------------------------------------------
def test_census_identifies_every_host_and_writes_nothing_on_them(yard: Path) -> None:
    fleet = Path(os.environ["SM_FLEET"])
    before = _tree(fleet)
    assert yard_cmd.run_census("all") == 0
    assert _tree(fleet) == before, "the census must not write on a host"
    assert sorted(_calls(yard)) == sorted(FLEET), "one SSH session per host"
    cards = _postcards()
    assert sorted(cards) == sorted(FLEET)
    facts = {name: card["facts"] for name, card in cards.items()}

    assert (facts["web01"]["os_id"], facts["web01"]["os_version"], cards["web01"]["family"]) == ("ubuntu", "24.04", "debian")
    # Oracle Linux is RHEL-family; the UEK kernel string and SELinux mode are kept as seen.
    assert (facts["app01"]["os_id"], facts["app01"]["os_version"], cards["app01"]["family"]) == ("ol", "9.4", "rhel")
    assert facts["app05"]["os_version"] == "8.9"
    assert "el9uek" in facts["app01"]["kernel_rel"] and cards["app01"]["uek"] is True
    assert "el8uek" in facts["app05"]["kernel_rel"] and cards["web01"]["uek"] is False
    assert facts["app01"]["selinux"] == "enforcing" and facts["web01"]["selinux"] == ""
    assert (facts["app01"]["pkg"], facts["app01"]["init"]) == ("dnf", "systemd")
    # No os-release: Solaris is recognised through uname, AIX through oslevel.
    assert (facts["sol01"]["os_id"], facts["sol01"]["os_version"], facts["sol01"]["zone"]) == ("solaris", "5.11", "global")
    assert (facts["aix01"]["os_id"], facts["aix01"]["os_version"], facts["aix01"]["lpar"]) == ("aix", "7300-02-02-2420", "prodcore7")
    # The ladders: the first tool that exists, never a guess.
    assert [facts[h]["checksum_tool"] for h in ("web01", "sol01", "aix01")] == ["sha256sum", "digest", "cksum"]
    assert [facts[h]["service_tool"] for h in ("web01", "edge01", "sol01", "aix01")] == ["systemctl", "openrc", "svcs", "lssrc"]
    assert [facts[h]["pkg"] for h in ("edge01", "sol01", "aix01")] == ["apk", "pkg", "installp"]
    assert facts["edge01"]["has_systemctl"] == "no" and facts["edge01"]["has_rsync"] == "yes"
    # nproc came from the fixture, not from the machine running the test.
    assert {f["nproc"] for f in facts.values()} == {"3"}
    assert all(card["clock_skew_sec"] == 0 for card in cards.values())


def test_census_keeps_a_csv_and_one_ledger_entry_without_output(yard: Path) -> None:
    assert yard_cmd.run_census("all") == 0
    tables = list(Path(".shiftmule/census").glob("census-*.csv"))
    jsonl = list(Path(".shiftmule/census").glob("census-*.jsonl"))
    assert len(tables) == 1 and len(jsonl) == 1
    assert oct(jsonl[0].stat().st_mode & 0o777) == "0o600"
    rows = list(csv.DictReader(tables[0].open(encoding="utf-8")))
    assert [r["host"] for r in rows] == list(FLEET)
    assert {r["host"]: r["os_id"] for r in rows}["app05"] == "ol"
    entries = ledger.load_entries(".")
    assert [e["event"]["kind"] for e in entries] == ["yard_census"]
    assert entries[0]["event"] == {"kind": "yard_census", "hosts": 6, "answered": 6,
                                   "census_sha256": entries[0]["event"]["census_sha256"]}
    assert "change" not in entries[0]["event"]


def test_census_reports_a_host_that_does_not_answer(yard: Path) -> None:
    Path("inventory.yml").write_text("defaults: {user: ops}\nhosts:\n  web01: {}\n  ghost: {}\n", encoding="utf-8")
    assert yard_cmd.run_census("all") == 1
    cards = {json.loads(line)["host"]: json.loads(line)
             for line in next(Path(".shiftmule/census").glob("*.jsonl")).read_text().splitlines()}
    assert cards["ghost"]["ok"] is False and "Connection refused" in cards["ghost"]["error"]
    assert "ghost" not in _postcards() and "web01" in _postcards()


def test_what_a_host_prints_is_treated_as_untrusted() -> None:
    hostile = "os_id=ol\nBAD KEY=1\n=nokey\nos_version=9.4\x1b[31m\x00\nlong=" + "x" * 900 + "\n$(rm -rf /)=1\nno equals sign\n"
    facts = census.parse_facts(hostile)
    assert facts == {"os_id": "ol", "os_version": "9.4[31m", "long": "x" * census.MAX_VALUE}
    # A cell a spreadsheet would run as a formula is neutralised.
    row = census.csv_row({"host": "h", "ok": True, "clock_skew_sec": -3,
                          "facts": {"os_id": "=cmd|' /C calc'!A0", "os_version": "@SUM(1)", "zone": "-global"}})
    assert row[census.CSV_COLUMNS.index("os_id")].startswith("'=")
    assert row[census.CSV_COLUMNS.index("os_version")].startswith("'@")
    assert row[census.CSV_COLUMNS.index("zone")] == "'-global"
    # The skew is this node's own number, so a negative one stays a number.
    assert row[census.CSV_COLUMNS.index("clock_skew_sec")] == "-3"


def test_the_shipped_script_stays_posix() -> None:
    script = census.script_text()
    assert script.startswith("#!/bin/sh\n")
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    for banned in ("[[", "]]", "function ", "local ", "sha256sum -", "stat -c", "<<<", "declare ", "&>"):
        assert banned not in code, "census.sh must stay POSIX sh: found %r" % banned


def test_old_postcards_are_not_from_this_shift(yard: Path) -> None:
    assert yard_cmd.run_census("web01") == 0
    assert "web01" in census.fresh_postcards(".", max_age_hours=12)
    assert census.fresh_postcards(".", max_age_hours=0) == {}


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------
def test_lint_checks_needs() -> None:
    inv = Inventory.from_dict({"hosts": {"box": {"address": "10.0.0.5"}}})
    base = {"name": "p", "hosts": "all", "tasks": [{"shell": "true"}]}
    assert lint_playbook(dict(base, needs=["rsync", "apt-get"]), "p.yml", inv)[0] == []
    assert lint_playbook(base, "p.yml", inv)[0] == []
    for bad in ("rsync", [], ["rsync; rm -rf /"], ["a", "a"], [3]):
        assert lint_playbook(dict(base, needs=bad), "p.yml", inv)[0], "needs: %r must not lint" % (bad,)


def test_contract_from_census_matches_a_second_probe_and_opens_no_session(yard: Path) -> None:
    assert yard_cmd.run_census("all") == 0
    inv = pb_cmd.load_inventory(None)
    hosts = inv.select("all")
    yard.unlink()
    from_census = contract.check(NEEDS, hosts, inv, postcards=_postcards())
    assert _calls(yard) == [], "a postcard from this shift means no second SSH session"
    probed = contract.check(NEEDS, hosts, inv, force_probe=True)
    assert sorted(_calls(yard)) == sorted(FLEET)
    assert [(v.host, v.ok, v.missing) for v in from_census] == [(v.host, v.ok, v.missing) for v in probed]
    assert {v.source for v in from_census} == {"census"} and {v.source for v in probed} == {"probe"}
    assert [v.host for v in from_census if v.ok] == list(EXPECT_PASS)
    assert {v.host: v.missing for v in from_census if v.ok is False} == EXPECT_REFUSED


def test_contract_ignores_a_postcard_for_a_different_address(yard: Path) -> None:
    assert yard_cmd.run_census("web01") == 0
    inv = Inventory.from_dict({"hosts": {"web01": {"address": "somewhere-else"}}})
    assert contract.from_postcard(inv.hosts["web01"], NEEDS, _postcards()["web01"]) is None
    # ...and one that says nothing about a needed tool cannot answer either.
    real = pb_cmd.load_inventory(None).hosts["web01"]
    assert contract.from_postcard(real, ["rsync", "findmnt"], _postcards()["web01"]) is None


def test_yard_contract_command(yard: Path, capsys) -> None:
    assert yard_cmd.run_contract("baseline.yml") == 0
    out = capsys.readouterr().out
    assert "3 can take this playbook, 3 refused, 0 unknown" in out
    assert "REFUSED: missing rsync, sha256sum, systemctl" in out and "REFUSED: missing systemctl" in out
    assert yard_cmd.run_contract("baseline.yml", strict=True) == EX_CONTRACT
    Path("plain.yml").write_text("name: plain\nhosts: all\ntasks:\n  - shell: uptime\n", encoding="utf-8")
    assert yard_cmd.run_contract("plain.yml") == 0
    assert "declares no needs:" in capsys.readouterr().out


def test_dry_run_prints_the_matrix_and_opens_no_socket(yard: Path, capsys) -> None:
    assert pb_cmd.run_playbook("baseline.yml") == 0
    out = capsys.readouterr().out
    assert _calls(yard) == [], "a dry run must not contact a host, even to check the contract"
    assert "Contract — needs: rsync, sha256sum, systemctl" in out and "unknown: no census from this shift" in out
    assert yard_cmd.run_census("all") == 0
    yard.unlink()
    capsys.readouterr()
    assert pb_cmd.run_playbook("baseline.yml") == 0
    out = capsys.readouterr().out
    assert _calls(yard) == []
    assert "REFUSED: missing systemctl" in out and "skipped — missing rsync, sha256sum, systemctl" in out


def test_apply_skips_refused_hosts_and_the_rest_still_run(yard: Path, capsys) -> None:
    fleet = Path(os.environ["SM_FLEET"])
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change=CHANGE, forks=4) == 0
    out = capsys.readouterr().out
    assert "3 host(s) skipped by the contract; the others ran." in out
    # Applied hosts wrote a role file; refused hosts have no fleet directory.
    assert [h for h in FLEET if (fleet / h / "root" / "fleet" / "role").is_file()] == list(EXPECT_PASS)
    assert [h for h in FLEET if (fleet / h / "root" / "fleet").exists()] == list(EXPECT_PASS)
    # A refused host got exactly one read-only question and nothing else.
    assert {h: _calls(yard).count(h) for h in EXPECT_REFUSED} == dict.fromkeys(EXPECT_REFUSED, 1)

    event = ledger.load_entries(".")[-1]["event"]
    assert event["change"] == CHANGE and event["needs"] == NEEDS and event["mode"] == "apply" and event["rc"] == 0
    assert event["applied"] == list(EXPECT_PASS) and event["failed"] == []
    assert {s["host"]: s["why"] for s in event["skipped"]} == {
        "edge01": "missing systemctl", "sol01": "missing rsync, sha256sum, systemctl",
        "aix01": "missing rsync, sha256sum, systemctl"}
    run = json.loads((Path(".shiftmule/runs") / event["run_id"] / "run.json").read_text())
    by_host = {h["host"]: h for h in run["hosts"]}
    assert by_host["sol01"] == {"host": "sol01", "status": "skipped", "note": "missing rsync, sha256sum, systemctl", "tasks": []}
    assert run["change"] == CHANGE and run["needs"] == NEEDS and by_host["web01"]["tasks"][0]["status"] == "ran"


def test_strict_contract_exits_4_and_so_does_a_run_that_skipped_everyone(yard: Path) -> None:
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, strict_contract=True) == EX_CONTRACT
    assert ledger.load_entries(".")[-1]["event"]["rc"] == EX_CONTRACT
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, limit="web01,app01", strict_contract=True) == 0
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, limit="sol01,aix01") == EX_CONTRACT


def test_an_unreachable_host_is_a_failure_not_a_skip(yard: Path) -> None:
    Path("inventory.yml").write_text("defaults: {user: ops}\nhosts:\n  web01: {}\n  ghost: {}\n", encoding="utf-8")
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True) == 1
    event = ledger.load_entries(".")[-1]["event"]
    assert event["failed"] == ["ghost"] and event["skipped"] == [] and event["applied"] == ["web01"]


def test_a_playbook_without_needs_behaves_exactly_as_before(yard: Path, capsys) -> None:
    Path("plain.yml").write_text("name: plain\nhosts: web01,sol01\ntasks:\n  - name: say\n    shell: echo hi\n", encoding="utf-8")
    assert pb_cmd.run_playbook("plain.yml", apply_mode=True) == 0
    assert "Contract" not in capsys.readouterr().out
    assert _calls(yard).count("sol01") == 2, "reachability check and the task: no contract probe"
    event = ledger.load_entries(".")[-1]["event"]
    assert sorted(event) == ["dry_run", "hosts", "kind", "mode", "playbook", "rc", "run_id", "run_json_sha256"]


# ---------------------------------------------------------------------------
# Change stamp
# ---------------------------------------------------------------------------
def test_gate_is_off_by_default(yard: Path) -> None:
    assert load_change_policy(None) == ChangePolicy()
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, limit="web01") == 0


def test_gate_refuses_apply_before_any_host_is_touched(yard: Path, capsys) -> None:
    _prod_profile()
    assert yard_cmd.run_census("all") == 0          # exempt: it does not mutate
    yard.unlink()
    before = _ledger_text()
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, profile="prod") == pb_cmd.EX_USAGE
    err = capsys.readouterr().out
    assert "requires a change id" in err and "--change ID" in err and "profile prod" in err
    assert _calls(yard) == [], "a refused apply must not contact a host"
    assert _ledger_text() == before, "a refused apply must not grow the ledger"
    assert not Path(".shiftmule/runs").exists()
    for bad in ("CHG-12", "chg-10482", "INC-10482", "CHG-10482; rm -rf /"):
        assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, profile="prod", change=bad) == pb_cmd.EX_USAGE
    assert _calls(yard) == [] and _ledger_text() == before
    # Dry run and assess stay exempt; the stamped apply goes through.
    assert pb_cmd.run_playbook("baseline.yml", profile="prod") == 0
    assert pb_cmd.run_playbook("baseline.yml", assess=True, profile="prod", limit="web01") == 0
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, profile="prod", change=CHANGE) == 0
    assert ledger.load_entries(".")[-1]["event"]["change"] == CHANGE


def test_gate_reads_project_config_and_fails_closed(yard: Path) -> None:
    Path(".shiftmule/config.yaml").write_text("policy:\n  require_change: true\n", encoding="utf-8")
    assert load_change_policy(None).require_change is True
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True) == pb_cmd.EX_USAGE
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change="CHG-1", limit="web01") == 0
    Path(".shiftmule/config.yaml").unlink()
    Path(".shiftmule/config.ini").write_text("[policy]\nrequire_change = yes\nchange_pattern = ^CHG-[0-9]{4,}$\n", encoding="utf-8")
    assert load_change_policy(None) == ChangePolicy(True, "^CHG-[0-9]{4,}$", ".shiftmule/config.ini")
    # A profile overlay wins over the project file.
    Path(".shiftmule/profiles").mkdir()
    Path(".shiftmule/profiles/lab.yaml").write_text("policy:\n  require_change: false\n", encoding="utf-8")
    assert load_change_policy("lab").require_change is False
    # Unreadable or unknown: refuse, never treat as off.
    with pytest.raises(PolicyError):
        load_change_policy("missing")
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, profile="missing", change=CHANGE) == pb_cmd.EX_USAGE
    for broken in ("policy: yes\n", "policy:\n  require_change: maybe\n", "policy:\n  require_chnage: true\n",
                   'policy:\n  change_pattern: "["\n'):
        Path(".shiftmule/profiles/lab.yaml").write_text(broken, encoding="utf-8")
        with pytest.raises(PolicyError):
            load_change_policy("lab")
    # A broken policy stops an apply. It does not stop a look: a dry run and an
    # unstamped assessment have nothing to gate and do not read the policy.
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, profile="lab", change=CHANGE) == pb_cmd.EX_USAGE
    assert pb_cmd.run_playbook("baseline.yml", profile="lab") == 0
    assert pb_cmd.run_playbook("baseline.yml", profile="missing") == 0
    assert pb_cmd.run_playbook("baseline.yml", assess=True, profile="lab", limit="web01") == 0
    assert pb_cmd.run_playbook("baseline.yml", assess=True, profile="lab", limit="web01", change=CHANGE) == pb_cmd.EX_USAGE


def test_change_ids_are_safe_to_file_and_print() -> None:
    off = ChangePolicy()
    assert change_problem(off, None, mutating=True) is None
    assert change_problem(off, "CHG-10482", mutating=True) is None
    for bad in ("", "../x", "a b", "x" * 65, "<script>", "CHG/1"):
        assert change_problem(off, bad, mutating=False), "%r must be refused" % bad
    # The pattern must match the whole id, not a piece of it.
    assert change_problem(ChangePolicy(True, "CHG-[0-9]{4,}", "t"), "xCHG-10482x", mutating=True)


def test_exec_is_gated_too_and_a_stamped_exec_keeps_no_command_text(yard: Path) -> None:
    _prod_profile()
    secret = "echo hunter2-in-a-command"
    assert pb_cmd.run_exec("web01", [secret], apply_mode=True, profile="prod") == pb_cmd.EX_USAGE
    assert _calls(yard) == [] and _ledger_text() == ""
    assert pb_cmd.run_exec("web01", [secret], profile="prod") == 0          # dry run: exempt
    assert pb_cmd.run_exec("web01", [secret], apply_mode=True, profile="prod", change=CHANGE) == 0
    event = ledger.load_entries(".")[-1]["event"]
    assert event["change"] == CHANGE and event["playbook"] == "exec (ad-hoc command)"
    record = (Path(".shiftmule/runs") / event["run_id"] / "run.json").read_text()
    assert "hunter2" not in record and "hunter2" not in _ledger_text()


# ---------------------------------------------------------------------------
# Canary, chain, evidence pack
# ---------------------------------------------------------------------------
def test_task_output_never_reaches_the_ledger_the_record_or_the_pack(yard: Path, capsys) -> None:
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change=CHANGE) == 0
    assert CANARY in capsys.readouterr().out, "the operator still sees task output on the terminal"
    assert audit_cmd.run_audit("pack", change=CHANGE) == 0
    stored = [p for p in Path(".shiftmule").rglob("*") if p.is_file()]
    assert len(stored) >= 3
    for path in stored:
        assert CANARY not in path.read_text(encoding="utf-8"), "task output leaked into %s" % path


def test_ledger_chain_holds_and_tampering_is_caught(yard: Path, tmp_path: Path) -> None:
    assert yard_cmd.run_census("all") == 0
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change=CHANGE) == 0
    assert pb_cmd.run_playbook("baseline.yml", assess=True, change=CHANGE) == 0
    result = ledger.verify_chain(".")
    assert result.ok and result.count == 3 and len(result.root) == 64
    assert [e["event"]["kind"] for e in ledger.load_entries(".")] == ["yard_census", "playbook_run", "playbook_run"]
    # Wipe the skipped list on a copy: the copy must fail at that entry.
    copy = tmp_path / "copy"
    shutil.copytree(".shiftmule", copy / ".shiftmule")
    path = ledger.ledger_path(copy)
    lines = path.read_text().splitlines()
    entry = json.loads(lines[1])
    entry["event"]["skipped"] = []
    lines[1] = json.dumps(entry, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n")
    tampered = ledger.verify_chain(copy)
    assert not tampered.ok and tampered.bad_seq == 1 and "tampered content at seq 1" in tampered.detail
    with pytest.raises(pack_mod.PackError, match="does not verify"):
        pack_mod.gather(CHANGE, root=copy, generated_at="2026-12-20T00:00:00Z")


def test_evidence_pack_names_the_change_and_what_happened(yard: Path, capsys) -> None:
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change=CHANGE) == 0
    assert pb_cmd.run_playbook("baseline.yml", apply_mode=True, change="CHG-99999", limit="web01") == 0
    assert audit_cmd.run_audit("pack", change=CHANGE) == 0
    path = Path(".shiftmule/audit/packs") / ("%s.html" % CHANGE)
    assert str(path) in capsys.readouterr().out
    page = path.read_text(encoding="utf-8")
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert page.startswith("<!DOCTYPE html>") and "<script" not in page and "http" not in page
    for expected in (CHANGE, "baseline", "record the fleet role", "web01", "app05",
                     "missing rsync, sha256sum, systemctl", "missing systemctl", ledger.compute_root(".")):
        assert expected in page, "the pack should mention %r" % expected
    assert "CHG-99999" not in page, "another change's run does not belong in this pack"
    assert audit_cmd.run_audit("pack", change="CHG-00000") == 1
    assert audit_cmd.run_audit("pack", change="../../etc/passwd") == 1
    out = Path("elsewhere") / "pack.html"
    assert audit_cmd.run_audit("pack", change=CHANGE, out=str(out)) == 0 and out.is_file()


def test_evidence_pack_escapes_names_and_distrusts_an_edited_run_record(yard: Path) -> None:
    Path("hostile.yml").write_text(textwrap.dedent("""\
        name: "<b>bold</b> playbook"
        hosts: web01
        tasks:
          - name: "<img src=x onerror=alert(1)>"
            shell: "true"
        """), encoding="utf-8")
    assert pb_cmd.run_playbook("hostile.yml", apply_mode=True, change=CHANGE) == 0
    pack = pack_mod.gather(CHANGE, root=".", generated_at="2026-12-20T00:00:00Z")
    page = pack_mod.render(pack)
    assert "<img" not in page and "&lt;img src=x" in page and "<b>bold" not in page
    # Edit the run record after the fact: the pack says so and stops quoting it.
    run_json = Path(".shiftmule/runs") / pack.entries[0].event["run_id"] / "run.json"
    run_json.write_text(run_json.read_text().replace("web01", "web99"), encoding="utf-8")
    page = pack_mod.render(pack_mod.gather(CHANGE, root=".", generated_at="2026-12-20T00:00:00Z"))
    assert "does NOT match the SHA-256 in the ledger" in page and "web99" not in page
    run_json.unlink()
    page = pack_mod.render(pack_mod.gather(CHANGE, root=".", generated_at="2026-12-20T00:00:00Z"))
    assert "no longer on disk" in page and "applied to 1 host(s): web01" in page
    # An assessment whose record is gone read the host; it did not apply to it.
    assert pb_cmd.run_playbook("hostile.yml", assess=True, change="CHG-20000", record=True) == 0
    entry = ledger.load_entries(".")[-1]["event"]
    (Path(".shiftmule/runs") / entry["run_id"] / "run.json").unlink()
    page = pack_mod.render(pack_mod.gather("CHG-20000", root=".", generated_at="2026-12-20T00:00:00Z"))
    assert "read 1 host(s): web01" in page and "applied to" not in page
