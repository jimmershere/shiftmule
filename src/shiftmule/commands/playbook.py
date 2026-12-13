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

from shiftmule.playbook.engine import LintError, Runner, Sink, capture, lint_playbook, load_playbook, shown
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


def _state_root() -> Path:
    """Run records live with the project when there is one, else per-user."""
    if Path(".shiftmule").is_dir():
        return Path(".")
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "shiftmule"


def record_run(manifest: dict) -> Path | None:
    """Write run.json and chain it into the audit ledger. Best-effort: a record
    failure must never fail an otherwise-good run."""
    try:
        from shiftmule import ledger

        root = _state_root()
        run_dir = root / ".shiftmule" / "runs" / manifest["run_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        for directory in (run_dir, run_dir.parent, run_dir.parent.parent):
            directory.chmod(0o700)
        run_json = run_dir / "run.json"
        run_json.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        run_json.chmod(0o600)
        ledger.append_event(
            {"kind": "playbook_run", "run_id": manifest["run_id"], "playbook": manifest["playbook"],
             "rc": manifest["rc"], "dry_run": manifest["dry_run"], "mode": manifest.get("mode", "apply"),
             "hosts": len(manifest["hosts"]),
             "run_json_sha256": hashlib.sha256(run_json.read_bytes()).hexdigest()},
            ts=manifest["finished_at"], root=root)
        return run_json
    except Exception:  # noqa: BLE001 - never let bookkeeping fail a run
        return None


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
                 forks: int = 1, quiet: bool = False, record: bool = True, assess: bool = False) -> int:
    sink = Sink(quiet)
    inv = _inventory(inventory, Sink())
    if inv is None:
        return 1
    doc = _load_checked(path, inv, Sink())
    if doc is None:
        return 1
    try:
        runner = Runner(doc, path, inventory=inv, cli_vars=parse_vars(cli_vars),
                        apply_mode=apply_mode, assume_yes=assume_yes, quiet=quiet, assess=assess)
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
    started = datetime.now(timezone.utc).strftime(TS_FORMAT)
    rc = runner.run(hosts, forks=forks)
    runner.summary()
    if (apply_mode or assess) and record:
        written = record_run(runner.manifest(rc, started, datetime.now(timezone.utc).strftime(TS_FORMAT)))
        if written:
            sink.log("  %srun record: %s (chained into the audit ledger)%s" % (sink.c["dim"], written, sink.c["rst"]))
    return rc


# ---------------------------------------------------------------------------
# exec — one command, many hosts
# ---------------------------------------------------------------------------
def run_exec(pattern: str, command: list[str], *, inventory: str | None = None, become: bool = False,
             apply_mode: bool = False, forks: int = 5, limit: str | None = None) -> int:
    """Ad-hoc: run one shell command on every host a pattern selects."""
    if not command:
        Sink().err("exec needs a command: shiftmule exec PATTERN -- uptime")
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
    runner = Runner(doc, "exec", inventory=inv, apply_mode=apply_mode, assume_yes=True)
    try:
        hosts = runner.hosts(limit)
    except (InventoryError, TemplateError) as exc:
        sink.err(str(exc))
        return 1
    rc = runner.run(hosts, forks=forks)
    runner.summary()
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
