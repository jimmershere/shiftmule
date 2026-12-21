"""``shiftmule yard census | contract`` — know which hosts can take a playbook.

Both commands only read. ``census`` runs one POSIX script per host and keeps
the answers on the control node. ``contract`` prints, for one playbook, which
hosts have every command its ``needs:`` lists and which do not.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from shiftmule import ledger
from shiftmule.paths import state_root
from shiftmule.playbook.engine import EX_CONTRACT, LintError, Runner, Sink, lint_playbook, load_playbook
from shiftmule.playbook.inventory import InventoryError, load_inventory
from shiftmule.playbook.template import TemplateError
from shiftmule.yard import census as census_mod
from shiftmule.yard import contract as contract_mod
from shiftmule.yard import platforms as platforms_mod

EX_USAGE = 64
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"


def _inventory(path: str | None, sink: Sink):
    try:
        inv = load_inventory(path)
    except InventoryError as exc:
        sink.err(str(exc))
        return None
    if not inv.hosts:
        sink.warn("no inventory found. Create one with: shiftmule start")
        return None
    return inv


def run_census(pattern: str = "all", *, inventory: str | None = None, forks: int = 8, record: bool = True) -> int:
    """Ask every selected host what it is. Read-only; exits 1 if any did not answer."""
    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    try:
        hosts = inv.select(pattern)
    except InventoryError as exc:
        sink.err(str(exc))
        return 1
    sink.head1("shiftmule yard census — %d host(s), read-only" % len(hosts))
    now = datetime.now(timezone.utc)
    cards = census_mod.take(inv, hosts, forks=forks)
    width = max(len(h.name) for h in hosts)
    for card in cards:
        if not card.get("ok"):
            sink.err("%-*s  no answer: %s" % (width, card["host"], card.get("error", "?")))
            continue
        f = card["facts"]
        extras = [("selinux=" + f["selinux"]) if f.get("selinux") else "",
                  ("zone=" + f["zone"]) if f.get("zone") else "",
                  ("lpar=" + f["lpar"]) if f.get("lpar") else "",
                  "uek" if card.get("uek") else "",
                  ("clock skew %+ds" % card["clock_skew_sec"]) if card.get("clock_skew_sec") else "",
                  "" if f.get("has_rsync") == "yes" else "no rsync",
                  "census only" if card.get("tier") == platforms_mod.CENSUS_ONLY else "",
                  "limited" if card.get("tier") == platforms_mod.LIMITED else "",
                  platforms_mod.in_plan(f)[1]]
        sink.ok("%-*s  %-8s %-16s init=%-8s pkg=%-8s sum=%-10s %s" % (
            width, card["host"], f.get("os_id", "?"), f.get("os_version", "?"), f.get("init", "?"),
            f.get("pkg", "?"), f.get("checksum_tool", "?"), "  ".join(e for e in extras if e)))
    answered = sum(1 for c in cards if c.get("ok"))
    sink.head2("Summary")
    sink.log("  %d answered, %d did not. Nothing was written on any host." % (answered, len(cards) - answered))
    if record:
        root = state_root()
        jsonl, table = census_mod.store(cards, root, now.strftime(STAMP_FORMAT))
        sink.log("  %spostcards: %s%s" % (sink.c["dim"], jsonl, sink.c["rst"]))
        sink.log("  %stable:     %s%s" % (sink.c["dim"], table, sink.c["rst"]))
        try:
            ledger.append_event(
                {"kind": "yard_census", "hosts": len(cards), "answered": answered,
                 "census_sha256": hashlib.sha256(jsonl.read_bytes()).hexdigest()},
                ts=now.strftime(TS_FORMAT), root=root)
        except Exception:  # noqa: BLE001 - bookkeeping never fails a census
            pass
    return 0 if answered == len(cards) else 1


def run_contract(path: str, *, inventory: str | None = None, cli_vars: list[str] | None = None,
                 limit: str | None = None, probe: bool = False, strict: bool = False, forks: int = 8,
                 max_age_hours: float = census_mod.DEFAULT_MAX_AGE_HOURS) -> int:
    """Print the contract matrix for one playbook. Read-only."""
    from shiftmule.commands.playbook import parse_vars

    sink = Sink()
    inv = _inventory(inventory, sink)
    if inv is None:
        return 1
    try:
        doc = load_playbook(path)
    except LintError as exc:
        sink.err(str(exc))
        return 1
    problems, _ = lint_playbook(doc, path, inv)
    if problems:
        for problem in problems:
            sink.err(problem)
        sink.err("refusing to use a playbook that does not lint: %s" % path)
        return 1
    needs = list(doc.get("needs") or [])
    sink.head1("shiftmule yard contract — %s" % doc.get("name", path))
    if not needs:
        sink.info("this playbook declares no needs:, so every host is eligible and nothing is checked.")
        sink.info("add a line such as  needs: [rsync, sha256sum, systemctl]  to turn the contract on.")
        return 0
    try:
        hosts = Runner(doc, path, inventory=inv, cli_vars=parse_vars(cli_vars)).hosts(limit)
    except (InventoryError, TemplateError, ValueError) as exc:
        sink.err(str(exc))
        return 1
    if not hosts:
        sink.err("no host matches %r in %s" % (limit, path))
        return EX_USAGE
    postcards = census_mod.fresh_postcards(state_root(), max_age_hours=max_age_hours)
    verdicts = contract_mod.check(needs, hosts, inv, postcards=postcards, force_probe=probe, forks=forks)
    print_matrix(sink, needs, verdicts, postcards)
    refused = [v for v in verdicts if v.ok is False]
    unknown = [v for v in verdicts if v.ok is None]
    sink.head2("Summary")
    sink.log("  %d can take this playbook, %d refused, %d unknown. Nothing was changed."
             % (len(verdicts) - len(refused) - len(unknown), len(refused), len(unknown)))
    if unknown:
        return 1
    return EX_CONTRACT if strict and refused else 0


def run_platforms() -> int:
    """Print what ShiftMule can do on each kind of host, and where the last
    census put each host. Reads local files only."""
    sink = Sink()
    sink.head1("shiftmule yard platforms — what is supported, what is limited, and what is only planned")
    verbs = [v for v, _ in platforms_mod.LINUX_GNU.verbs]
    sink.log("%s  %-22s %-12s %s%s" % (sink.c["dim"], "platform", "tier", " ".join("%-12s" % v for v in verbs), sink.c["rst"]))
    for platform in platforms_mod.ALL:
        sink.log("  %-22s %-12s %s" % (platform.label, platform.tier, " ".join("%-12s" % platform.verb(v) for v in verbs)))
    for platform in platforms_mod.ALL:
        sink.head2(platform.label)
        sink.log("  shell: %s   identity: %s" % (platform.shell, platform.identity))
        if platform.checksum:
            sink.log("  sha256: %s   copy: %s" % (" → ".join(platform.checksum), " → ".join(platform.copy)))
            sink.log("  service: %s   package: %s" % (platform.service, platform.package))
        for note in platform.notes:
            sink.info(note)
    sink.head2("What the words mean")
    sink.log("  yes        tested; a task may rely on it")
    sink.log("  refused    not offered on this platform: a task of that type stops and says so")
    sink.log("  planned    in the Unix plan (docs/unix-plan.md); not implemented")
    sink.log("  read-only  planned, and only to read state: no change until a real machine has been tested")
    sink.log("  no         not planned")
    postcards = census_mod.fresh_postcards(state_root(), max_age_hours=24 * 365)
    if postcards:
        sink.head2("Hosts in the latest census")
        width = max(len(name) for name in postcards)
        for name, card in postcards.items():
            facts = card.get("facts") or {}
            platform = platforms_mod.platform_for(facts)
            outside = platforms_mod.in_plan(facts)[1]
            sink.log("  %-*s  %-8s %-18s %-12s %s" % (width, name, facts.get("os_id", "?"), facts.get("os_version", "?")[:18],
                                                     platform.tier, outside))
    else:
        sink.info("no census yet: run `shiftmule yard census` to see which tier each host is in")
    return 0


def print_matrix(sink: Sink, needs: list[str], verdicts: list, postcards: dict) -> None:
    sink.head2("Contract — needs: %s" % ", ".join(needs))
    for i, row in enumerate(contract_mod.matrix_lines(needs, verdicts, postcards)):
        if i == 0:
            sink.log("%s%s%s" % (sink.c["dim"], row, sink.c["rst"]))
        else:
            sink.log(row)
