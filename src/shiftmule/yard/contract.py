"""Contract: does each host have the tools this playbook says it needs?

A playbook may declare ``needs: [rsync, sha256sum, systemctl]``. The check is
``command -v`` and nothing cleverer. A host that lacks a tool is *refused*: it
is skipped, named, and told which tool is missing, while the other hosts still
run. That turns "task error halfway through a change window" into "this host
cannot run this playbook", said before anything is touched.

Where the answer comes from, per host:

* a census postcard from this shift, if it answers for every needed tool — no
  second SSH session is opened;
* otherwise one read-only ``command -v`` probe, when probing is allowed;
* otherwise ``unknown`` (a dry run never opens a socket to find out).
"""

from __future__ import annotations

import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from shiftmule.playbook.inventory import Host, Inventory, InventoryError

from .census import parse_facts

TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._\-]{0,47}$")


@dataclass(frozen=True, slots=True)
class Verdict:
    host: str
    ok: bool | None            # True: has every tool. False: refused. None: unknown.
    missing: tuple[str, ...] = ()
    source: str = "none"       # census | probe | none
    detail: str = ""

    @property
    def reason(self) -> str:
        if self.ok is False:
            return "missing " + ", ".join(self.missing)
        return self.detail


def lint_needs(value) -> list[str]:
    """Problems with a playbook's ``needs:`` value."""
    if not isinstance(value, list) or not value:
        return ["needs: must be a non-empty list of command names, e.g. [rsync, sha256sum, systemctl]"]
    problems = []
    for item in value:
        if not isinstance(item, str) or not TOOL_RE.match(item):
            problems.append("needs: %r is not a command name (letters, digits, + . _ -)" % (item,))
    if len(set(map(str, value))) != len(value):
        problems.append("needs: lists a command more than once")
    return problems


def from_postcard(host: Host, needs: list[str], card: dict | None) -> Verdict | None:
    """A verdict from a census postcard, or None when it cannot answer."""
    if not card or card.get("address") != host.address:
        return None
    facts = card.get("facts") or {}
    if any(facts.get("has_" + tool) not in ("yes", "no") for tool in needs):
        return None
    missing = tuple(tool for tool in needs if facts["has_" + tool] == "no")
    return Verdict(host.name, not missing, missing, "census", "census %s" % card.get("taken_at", ""))


def probe_script(needs: list[str]) -> str:
    """The whole probe. Tool names have already passed TOOL_RE."""
    names = " ".join(shlex.quote(t) for t in needs)
    return ('for t in %s; do if command -v "$t" >/dev/null 2>&1; then echo "has_$t=yes"; '
            'else echo "has_$t=no"; fi; done\necho contract_end=1\n' % names)


def probe(inv: Inventory, host: Host, needs: list[str], *, timeout: float = 45.0) -> Verdict:
    try:
        argv = inv.ssh_argv(host, "sh -s")
        proc = subprocess.run(argv, input=probe_script(needs), capture_output=True, text=True, timeout=timeout)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", "timed out after %ss" % timeout
    except (OSError, InventoryError) as exc:
        rc, out, err = 127, "", str(exc)
    facts = parse_facts(out)
    if rc != 0 or facts.get("contract_end") != "1":
        last = (err.strip().splitlines() or ["probe exited %d" % rc])[-1]
        return Verdict(host.name, None, (), "none", "could not ask: %s" % last[:160])
    missing = tuple(tool for tool in needs if facts.get("has_" + tool) != "yes")
    return Verdict(host.name, not missing, missing, "probe", "probed just now")


def check(needs: list[str], hosts: list[Host], inv: Inventory, *, postcards: dict[str, dict] | None = None,
          allow_probe: bool = True, force_probe: bool = False, forks: int = 8) -> list[Verdict]:
    """One verdict per host, in the order given."""
    postcards = postcards or {}

    def one(host: Host) -> Verdict:
        if not force_probe:
            verdict = from_postcard(host, needs, postcards.get(host.name))
            if verdict is not None:
                return verdict
        if not allow_probe:
            return Verdict(host.name, None, (), "none", "no census from this shift (run: shiftmule yard census)")
        return probe(inv, host, needs)

    with ThreadPoolExecutor(max_workers=max(1, min(forks, len(hosts) or 1))) as pool:
        return list(pool.map(one, hosts))


def matrix_lines(needs: list[str], verdicts: list[Verdict], postcards: dict[str, dict] | None = None) -> list[str]:
    """The matrix as plain text rows: host, what it is, one mark per tool, verdict."""
    postcards = postcards or {}
    width = max([len(v.host) for v in verdicts] + [4])
    head = "  %-*s  %-18s %s  verdict" % (width, "host", "os", "  ".join(needs))
    rows = [head]
    for v in verdicts:
        facts = (postcards.get(v.host) or {}).get("facts") or {}
        what = ("%s %s" % (facts.get("os_id", ""), facts.get("os_version", ""))).strip() or "-"
        marks = []
        for tool in needs:
            mark = "?" if v.ok is None else ("no" if tool in v.missing else "yes")
            marks.append("%-*s" % (len(tool), mark))
        verdict = "pass" if v.ok else ("REFUSED: " + v.reason if v.ok is False else "unknown: " + v.reason)
        rows.append("  %-*s  %-18s %s  %s" % (width, v.host, what[:18], "  ".join(marks), verdict))
    return rows
