"""``shiftmule run | lint | hosts | exec | ping`` — playbooks and ad-hoc commands.

All five share one inventory and one SSH route per host (direct or through a
jump server, by key or by certificate), so what ``ping`` proves is exactly what
``run`` will use.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from shiftmule.change import PolicyError, change_problem, load_change_policy
from shiftmule.paths import state_root as _state_root
from shiftmule.playbook.engine import EX_CONTRACT, EX_DRIFT, LintError, Runner, Sink, capture, lint_playbook, load_playbook, shown
from shiftmule.playbook.inventory import Host, Inventory, InventoryError, load_inventory, strict_mode
from shiftmule.playbook.template import TemplateError, coerce_scalar

EX_USAGE = 64
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# stderr fragment -> what to do about it. First match wins.
SSH_HINTS = (
    ("host key verification failed", "host key not pinned: on a network you trust run `ssh-keyscan -H ADDRESS >> ~/.ssh/known_hosts` "
                                     "after checking the fingerprint, or set host_key_checking: accept-new for first enrolment"),
    ("remote host identification has changed", "the host key CHANGED since it was pinned — verify before trusting; do not just delete the old key"),
    ("permission denied", "the server refused this key/certificate: authorize the key (`shiftmule keys copy --hosts HOST --execute`) "
                          "or check the certificate's principals include the login user (`shiftmule ca status`)"),
    ("could not resolve hostname", "the name does not resolve: fix `address:` in the inventory or your DNS"),
    ("connection timed out", "no answer: host down, wrong address, or a firewall/jump in the way"),
    ("operation timed out", "no answer: host down, wrong address, or a firewall/jump in the way"),
    ("connection refused", "the host is up but sshd is not listening on that port"),
    ("no route to host", "no route: wrong network, or the host is asleep/off"),
    ("no such identity", "the identity file named in the inventory does not exist"),
    ("certificate invalid", "the certificate was rejected: expired, wrong principal, or signed by a CA the host does not trust"),
)


def parse_vars(pairs: list[str] | None) -> dict:
    out: dict = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ValueError("--var needs K=V, got %r" % pair)
        key, value = pair.split("=", 1)
        out[key] = coerce_scalar(value)
    return out


def _inventory(path: str | None, sink: Sink) -> Inventory | None:
    try:
        return load_inventory(path)
    except InventoryError as exc:
        sink.err(str(exc))
        return None


def record_run(manifest: dict) -> Path | None:
    """Write run.json and chain it into the audit ledger. Best-effort: a record
    failure must never fail an otherwise-good run."""
    try:
        from shiftmule import ledger

        root = _state_root()
        runs = root / ".shiftmule" / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        # Run ids are stamped to the second. Two runs in one second must not
        # share a directory: the later one would overwrite the record the
        # earlier ledger entry points at.
        base, attempt = manifest["run_id"], 1
        while True:
            run_dir = runs / manifest["run_id"]
            try:
                run_dir.mkdir()
                break
            except FileExistsError:
                attempt += 1
                manifest["run_id"] = "%s-%d" % (base, attempt)
        for directory in (run_dir, run_dir.parent, run_dir.parent.parent):
            directory.chmod(0o700)
        run_json = run_dir / "run.json"
        run_json.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        run_json.chmod(0o600)
        event = {"kind": "playbook_run", "run_id": manifest["run_id"], "playbook": manifest["playbook"],
                 "rc": manifest["rc"], "dry_run": manifest["dry_run"], "mode": manifest.get("mode", "apply"),
                 "hosts": len(manifest["hosts"]),
                 "run_json_sha256": hashlib.sha256(run_json.read_bytes()).hexdigest()}
        event.update(yard_fields(manifest))
        ledger.append_event(event, ts=manifest["finished_at"], root=root)
        return run_json
    except Exception:  # noqa: BLE001 - never let bookkeeping fail a run
        return None


def yard_fields(manifest: dict) -> dict:
    """What the ledger event gains from Yard: ``change``, ``needs``, ``applied``,
    ``skipped`` (and ``failed``). Host names and reasons only — never output.
    A run that used none of it adds nothing, so old events and new ones agree."""
    out: dict = {}
    if manifest.get("change"):
        out["change"] = manifest["change"]
    if manifest.get("needs"):
        out["needs"] = list(manifest["needs"])
    if out:
        hosts = manifest["hosts"]
        out["applied"] = [h["host"] for h in hosts if h["status"] in ("ok", "changed", "compliant", "drift")]
        out["skipped"] = [{"host": h["host"], "why": h.get("note", "")} for h in hosts if h["status"] == "skipped"]
        out["failed"] = [h["host"] for h in hosts if h["status"] in ("failed", "unreachable")]
    return out


def change_gate(profile: str | None, change: str | None, *, mutating: bool, sink: Sink) -> bool:
    """True when the command may go on. Runs before any host is touched and
    before anything is written; an unreadable policy refuses rather than passes.

    A command that neither mutates nor names a change has nothing to gate, so
    the policy is not even read: a dry run behaves exactly as it always has,
    whatever state the project's policy file is in."""
    if not mutating and change is None:
        return True
    try:
        policy = load_change_policy(profile)
    except PolicyError as exc:
        sink.err("cannot read the change policy: %s" % exc)
        sink.err("refusing to continue: a gate that cannot be read is not treated as off.")
        return False
    problem = change_problem(policy, change, mutating=mutating)
    if problem:
        sink.err(problem)
        return False
    return True


# ---------------------------------------------------------------------------
# lint / hosts / run
# ---------------------------------------------------------------------------
def run_lint(paths: list[str], *, inventory: str | None = None) -> int:
    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    rc = 0
    for path in paths:
        sink.head1("lint %s" % path)
        try:
            doc = load_playbook(path)
        except LintError as exc:
            sink.err(str(exc))
            rc = 1
            continue
        problems, notes = lint_playbook(doc, path, inv)
        for note in notes:
            sink.info(note)
        for problem in problems:
            sink.err(problem)
        if problems:
            sink.err("%d problem(s) in %s" % (len(problems), path))
            rc = 1
        else:
            hosts = doc.get("hosts")
            sink.ok("%s: %d host entr%s, %d task(s), OK" % (
                doc.get("name", path), 1 if isinstance(hosts, str) else len(hosts or []),
                "y" if isinstance(hosts, str) or len(hosts or []) == 1 else "ies", len(doc.get("tasks") or [])))
    return rc


def _load_checked(path: str, inv: Inventory, sink: Sink) -> dict | None:
    try:
        doc = load_playbook(path)
    except LintError as exc:
        sink.err(str(exc))
        return None
    problems, _ = lint_playbook(doc, path, inv)
    for problem in problems:
        sink.err(problem)
    if problems:
        sink.err("refusing to use a playbook that does not lint: %s" % path)
        return None
    return doc


def _print_hosts(sink: Sink, inv: Inventory, hosts: list[Host]) -> None:
    for h in hosts:
        auth = "certificate" if h.certificate else ("key" if h.identity else "ssh defaults")
        sink.log("  %-16s %-28s %-12s %s" % (h.name, h.target + (":%d" % h.port if h.port else ""), auth, inv.route(h)))


def run_hosts(path: str | None, *, inventory: str | None = None, cli_vars: list[str] | None = None,
              limit: str | None = None) -> int:
    """List the hosts a playbook targets — or, with no playbook, the inventory."""
    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    try:
        if path is None:
            if not inv.hosts:
                sink.warn("no inventory found. Create one with: shiftmule start")
                return 1
            sink.head1("inventory %s" % inv.path)
            _print_hosts(sink, inv, inv.select(limit or "all"))
            for group, members in inv.groups.items():
                sink.log("  %s@%-15s%s %s" % (sink.c["dim"], group, sink.c["rst"], ", ".join(members)))
            return 0
        doc = _load_checked(path, inv, sink)
        if doc is None:
            return 1
        runner = Runner(doc, path, inventory=inv, cli_vars=parse_vars(cli_vars))
        sink.head1("hosts in %s" % doc.get("name", path))
        _print_hosts(sink, inv, runner.hosts(limit))
        return 0
    except (InventoryError, TemplateError, ValueError) as exc:
        sink.err(str(exc))
        return 1


def run_playbook(path: str, *, inventory: str | None = None, cli_vars: list[str] | None = None,
                 limit: str | None = None, apply_mode: bool = False, assume_yes: bool = False,
                 forks: int = 1, quiet: bool = False, record: bool = True, assess: bool = False,
                 change: str | None = None, profile: str | None = None, strict_contract: bool = False) -> int:
    sink = Sink(quiet)
    # The change gate comes first: a refused apply contacts nothing and records nothing.
    if not change_gate(profile, change, mutating=apply_mode, sink=Sink()):
        return EX_USAGE
    inv = _inventory(inventory, Sink())
    if inv is None:
        return 1
    doc = _load_checked(path, inv, Sink())
    if doc is None:
        return 1
    try:
        runner = Runner(doc, path, inventory=inv, cli_vars=parse_vars(cli_vars),
                        apply_mode=apply_mode, assume_yes=assume_yes, quiet=quiet, assess=assess, change=change)
        hosts = runner.hosts(limit)
    except (InventoryError, TemplateError, ValueError) as exc:
        Sink().err(str(exc))
        return 1
    if not hosts:
        Sink().err("no host matches %r in %s" % (limit, path))
        return EX_USAGE
    assess = runner.assess
    sink.head1("shiftmule %s — %s" % ("apply" if apply_mode else ("assess" if assess else "dry run"), doc.get("name", path)))
    if doc.get("description"):
        sink.info(doc["description"])
    if change:
        sink.info("change: %s" % change)
    started = datetime.now(timezone.utc).strftime(TS_FORMAT)
    if doc.get("needs"):
        runner.refused = _contract(doc, hosts, inv, sink, connect=apply_mode or assess, forks=forks)
    elif apply_mode:
        _census_only_warning(hosts, sink)
    runner.facts = _facts(hosts)
    if apply_mode or assess:
        _aix_preview_warning(hosts, runner.facts, sink)
    by_platform = {name: why for name, why in _platform_check(doc, hosts, runner.facts, sink).items()
                   if name not in runner.refused}
    runner.refused.update(by_platform)
    rc = runner.run(hosts, forks=forks)
    runner.summary()
    skipped = [r for r in runner.results if r.status == "skipped"]
    if skipped:
        by = "the contract" if not by_platform else ("the contract or the platform check" if doc.get("needs")
                                                      else "the platform check")
        sink.log("  %s%d host(s) skipped by %s; the others ran.%s" % (sink.c["yel"], len(skipped), by, sink.c["rst"]))
        # A failure still wins. Otherwise a run that skipped every host cannot be
        # called a success, and --strict-contract makes any skip an error.
        if rc in (0, EX_DRIFT) and (strict_contract or len(skipped) == len(runner.results)):
            rc = EX_CONTRACT
    if (apply_mode or assess) and record:
        written = record_run(runner.manifest(rc, started, datetime.now(timezone.utc).strftime(TS_FORMAT)))
        if written:
            sink.log("  %srun record: %s (chained into the audit ledger)%s" % (sink.c["dim"], written, sink.c["rst"]))
    return rc


def _facts(hosts: list[Host]) -> dict[str, dict]:
    """Census facts for the hosts that have a fresh postcard taken at the
    address the run will use. Reads local files; opens no socket."""
    from shiftmule.yard import census as census_mod

    postcards = census_mod.fresh_postcards(_state_root())
    out: dict[str, dict] = {}
    for host in hosts:
        card = postcards.get(host.name)
        if card and card.get("address") == host.address and card.get("facts"):
            out[host.name] = card["facts"]
    return out


def _platform_check(doc: dict, hosts: list[Host], facts: dict[str, dict], sink: Sink) -> dict[str, str]:
    """Name the hosts whose kind (from the census) cannot take a task in this
    playbook. Returns {host: why}; such a host is skipped, like a contract
    refusal, before anything runs on it."""
    from shiftmule.yard.platforms import in_plan
    from shiftmule.yard.preflight import playbook_problems

    refused: dict[str, str] = {}
    shown_head = False
    for host in hosts:
        problems = playbook_problems(doc, facts.get(host.name))
        untested = in_plan(facts.get(host.name))[1] if host.name in facts else ""
        if not problems and not untested:
            continue
        if not shown_head:
            sink.head2("Platform — what each host's census says about this playbook")
            shown_head = True
        for problem in problems:
            sink.err("%s: %s" % (host.name, problem))
        if problems:
            refused[host.name] = problems[0] + (" (and %d more)" % (len(problems) - 1) if len(problems) > 1 else "")
        elif untested:
            sink.warn("%s: %s. The run goes ahead; nobody has watched ShiftMule work there." % (host.name, untested))
    return refused


def _aix_preview_warning(hosts: list[Host], facts: dict[str, dict], sink: Sink) -> None:
    """With the preview switch on, say so for every AIX host a run is about to
    connect to. The switch runs code no AIX system has ever run."""
    from shiftmule.yard.platforms import AIX, AIX_PREVIEW_ENV, aix_preview, platform_for

    if not aix_preview():
        return
    for host in hosts:
        if host.name in facts and platform_for(facts[host.name]) is AIX:
            sink.warn("%s is AIX %s and %s=1 is set: file, line, the copy by tar and read-only SRC will run there. "
                      "None of it has been proved on a real AIX system. Watch it."
                      % (host.name, facts[host.name].get("os_version", "?"), AIX_PREVIEW_ENV))


def _census_only_warning(hosts: list[Host], sink: Sink) -> None:
    """Say so when an apply targets a host the last census put in the
    census-only tier (Solaris, AIX). A warning, not a gate: a playbook without
    needs: behaves as it always has. Reads local postcards; opens no socket."""
    from shiftmule.yard import census as census_mod
    from shiftmule.yard.platforms import CENSUS_ONLY, aix_preview

    postcards = census_mod.fresh_postcards(_state_root())
    for host in hosts:
        card = postcards.get(host.name)
        if card and card.get("address") == host.address and card.get("tier") == CENSUS_ONLY:
            facts = card.get("facts") or {}
            if aix_preview():
                continue   # said once, by _aix_preview_warning, whether or not the playbook has needs:
            sink.warn("%s is %s %s: ShiftMule only reads such a host in this release (census). Tasks are untested there; "
                      "add needs: to the playbook to have it refused instead."
                      % (host.name, facts.get("os_id", "?"), facts.get("os_version", "?")))


def _contract(doc: dict, hosts: list[Host], inv: Inventory, sink: Sink, *, connect: bool, forks: int) -> dict[str, str]:
    """Check ``needs:`` and print the matrix. Returns {host: why} for refused
    hosts. A dry run reads census postcards only and opens no socket."""
    from shiftmule.commands.yard import print_matrix
    from shiftmule.yard import census as census_mod
    from shiftmule.yard import contract as contract_mod

    needs = list(doc["needs"])
    postcards = census_mod.fresh_postcards(_state_root())
    verdicts = contract_mod.check(needs, hosts, inv, postcards=postcards, allow_probe=connect, forks=max(forks, 8))
    print_matrix(sink, needs, verdicts, postcards)
    if not connect and any(v.ok is None for v in verdicts):
        sink.info("unknown hosts are checked when the run connects; to know now: shiftmule yard census")
    return {v.host: v.reason for v in verdicts if v.ok is False}


# ---------------------------------------------------------------------------
# exec — one command, many hosts
# ---------------------------------------------------------------------------
def run_exec(pattern: str, command: list[str], *, inventory: str | None = None, become: bool = False,
             apply_mode: bool = False, forks: int = 5, limit: str | None = None,
             change: str | None = None, profile: str | None = None) -> int:
    """Ad-hoc: run one shell command on every host a pattern selects."""
    if not command:
        Sink().err("exec needs a command: shiftmule exec PATTERN -- uptime")
        return EX_USAGE
    if not change_gate(profile, change, mutating=apply_mode, sink=Sink()):
        return EX_USAGE
    text = command[0] if len(command) == 1 else " ".join(command)
    doc = {"name": "exec", "hosts": pattern, "tasks": [{"name": text, "shell": text, "become": become}]}
    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    problems, _ = lint_playbook(doc, "exec", inv)
    if problems:
        for problem in problems:
            sink.err(problem)
        return 1
    runner = Runner(doc, "exec", inventory=inv, apply_mode=apply_mode, assume_yes=True, change=change)
    try:
        hosts = runner.hosts(limit)
    except (InventoryError, TemplateError) as exc:
        sink.err(str(exc))
        return 1
    started = datetime.now(timezone.utc).strftime(TS_FORMAT)
    # The same postcards a playbook run reads: a host whose census shows no
    # bash gets its command through /bin/sh here too.
    runner.facts = _facts(hosts)
    rc = runner.run(hosts, forks=forks)
    runner.summary()
    if apply_mode and change:
        # A stamped ad-hoc command leaves a record so the change can be shown
        # later. The command text is not kept: it may carry a secret.
        manifest = runner.manifest(rc, started, datetime.now(timezone.utc).strftime(TS_FORMAT))
        manifest["run_id"] = manifest["run_id"].replace("-run", "-exec")
        manifest["playbook"] = "exec (ad-hoc command)"
        for host in manifest["hosts"]:
            for task in host["tasks"]:
                task["name"] = "ad-hoc command (text not recorded)"
        written = record_run(manifest)
        if written:
            sink.log("  %srun record: %s (chained into the audit ledger)%s" % (sink.c["dim"], written, sink.c["rst"]))
    return rc


# ---------------------------------------------------------------------------
# ping — prove the route and the credentials, explain any failure
# ---------------------------------------------------------------------------
def cert_summary(path: str) -> tuple[bool, str]:
    """(usable, one-line description) for an OpenSSH certificate file."""
    if not os.path.isfile(path):
        return False, "certificate %s is missing (sign one: shiftmule ca sign --execute)" % path
    proc = subprocess.run(["ssh-keygen", "-L", "-f", path], capture_output=True, text=True)
    if proc.returncode != 0:
        return False, "%s is not a readable certificate" % path
    valid, principals, grab = "", [], False
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("Valid:"):
            valid = stripped.split(":", 1)[1].strip()
            grab = False
        elif stripped.startswith("Principals:"):
            grab = True
        elif grab and line.startswith("                ") and stripped and not stripped.endswith(":"):
            principals.append(stripped)
        else:
            grab = False
    usable = True
    if " to " in valid:
        end = valid.rsplit(" to ", 1)[1]
        try:
            usable = datetime.strptime(end, "%Y-%m-%dT%H:%M:%S") > datetime.now()
        except ValueError:
            usable = True
    state = "valid" if usable else "EXPIRED"
    return usable, "certificate %s: %s %s; principals: %s" % (path, state, valid or "forever", ", ".join(principals) or "any")


def hint_for(stderr: str) -> str | None:
    low = stderr.lower()
    for needle, hint in SSH_HINTS:
        if needle in low:
            return hint
    return None


def run_ping(pattern: str, *, inventory: str | None = None, forks: int = 5) -> int:
    """Connect to each host exactly as a playbook would; explain every failure."""
    from concurrent.futures import ThreadPoolExecutor

    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    if not inv.hosts:
        sink.warn("no inventory found. Create one with: shiftmule start")
        return 1
    try:
        hosts = inv.select(pattern)
    except InventoryError as exc:
        sink.err(str(exc))
        return 1

    def probe(host: Host) -> tuple[Host, int, str, str]:
        try:
            argv = inv.ssh_argv(host, "echo shiftmule-pong; sudo -n true 2>/dev/null && echo sudo-ok || echo sudo-no")
        except InventoryError as exc:
            return host, 255, "", str(exc)
        rc, out, errout = capture(argv, timeout=45)
        return host, rc, out, errout

    with ThreadPoolExecutor(max_workers=max(1, min(forks, len(hosts)))) as pool:
        results = list(pool.map(probe, hosts))

    failed = 0
    for host, rc, out, errout in results:
        sink.head2("%s  %s" % (host.name, host.target))
        sink.info("route: %s" % inv.route(host))
        if host.identity:
            (sink.info if os.path.isfile(host.identity) else sink.err)("key: %s%s" % (
                host.identity, "" if os.path.isfile(host.identity) else " (MISSING — shiftmule keys ensure --execute)"))
        if host.certificate:
            usable, text = cert_summary(host.certificate)
            (sink.info if usable else sink.err)(text)
        sink.info("host keys: StrictHostKeyChecking=%s" % strict_mode(host))
        if rc == 0 and "shiftmule-pong" in out:
            sink.ok("reachable; passwordless sudo: %s" % ("yes" if "sudo-ok" in out else "no (become: true will fail)"))
            continue
        failed += 1
        last = (errout.strip().splitlines() or ["ssh exited %d" % rc])[-1]
        sink.err("unreachable: %s" % last)
        hint = hint_for(errout)
        if hint:
            sink.warn("fix: %s" % hint.replace("HOST", host.name).replace("ADDRESS", host.address))
        try:
            sink.log("  %stry by hand: %s%s" % (sink.c["dim"], shown(inv.ssh_argv(host, "true")), sink.c["rst"]))
        except InventoryError:
            pass
    sink.head2("Summary")
    sink.log("  %d reachable, %d unreachable" % (len(results) - failed, failed))
    return 1 if failed else 0
