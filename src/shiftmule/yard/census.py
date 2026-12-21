"""Census: ask every host what it is, with one POSIX script and no agent.

``census.sh`` (next to this file) is piped to ``sh -s`` over the same SSH route
a playbook would use. It prints ``key=value`` lines and exits; nothing is
written on the host. The control node keeps the answers — one *postcard* per
host — in ``.shiftmule/census/census-<stamp>.jsonl`` with a CSV beside it.

What a host prints is untrusted input. Keys must match a fixed pattern, values
are stripped of control characters and capped, and CSV cells that a spreadsheet
would read as a formula are neutralised.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path

from shiftmule.playbook.inventory import Host, Inventory, InventoryError

from .platforms import platform_for

CENSUS_DIR = Path(".shiftmule") / "census"
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DEFAULT_MAX_AGE_HOURS = 12.0  # "this shift"
KEY_RE = re.compile(r"^[a-z][a-z0-9_.+\-]{0,47}$")
MAX_VALUE = 200
MAX_KEYS = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# Columns of the CSV, in the order a person reads them. Every other fact stays
# in the JSONL.
CSV_COLUMNS = ("host", "address", "answered", "os_id", "os_version", "family", "tier", "kernel_rel", "arch", "init",
               "pkg", "checksum_tool", "service_tool", "has_rsync", "selinux", "zone", "lpar",
               "clock_skew_sec", "disk_avail_kb", "nproc", "taken_at", "error")

# os-release ID -> family. Anything not listed is "unknown": the census reports
# what it saw and leaves the judgement to the contract.
_FAMILY = {
    "debian": "debian", "ubuntu": "debian", "pop": "debian", "linuxmint": "debian", "raspbian": "debian",
    "rhel": "rhel", "ol": "rhel", "rocky": "rhel", "almalinux": "rhel", "centos": "rhel", "fedora": "rhel", "amzn": "rhel",
    "sles": "suse", "opensuse-leap": "suse", "opensuse-tumbleweed": "suse",
    "alpine": "alpine", "solaris": "solaris", "aix": "aix",
    "omnios": "illumos", "openindiana": "illumos", "smartos": "illumos",
}


def script_text() -> str:
    """The census script, read from the package (works inside the zipapp too)."""
    return resources.files("shiftmule.yard").joinpath("census.sh").read_text(encoding="utf-8")


def parse_facts(stdout: str) -> dict[str, str]:
    """``key=value`` lines -> dict. Malformed lines are dropped, never guessed at."""
    facts: dict[str, str] = {}
    for line in stdout.splitlines():
        key, sep, value = line.partition("=")
        if not sep or not KEY_RE.match(key) or len(facts) >= MAX_KEYS:
            continue
        facts[key] = _CONTROL.sub("", value).strip()[:MAX_VALUE]
    return facts


def family_of(facts: dict[str, str]) -> str:
    os_id = facts.get("os_id", "").lower()
    if os_id in _FAMILY:
        return _FAMILY[os_id]
    for like in facts.get("os_like", "").lower().split():
        if like in _FAMILY:
            return _FAMILY[like]
    return "unknown"


def _skew(facts: dict[str, str], sent: float, received: float) -> int | None:
    """Host clock minus the control node's, in whole seconds. Approximate: the
    host reports to the second and the reading sits somewhere in the round trip."""
    try:
        host_clock = datetime.strptime(facts.get("clock", ""), TS_FORMAT).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None
    # The host's true time is somewhere in [host_clock, host_clock + 1). If that
    # second overlaps the round trip, the clocks agree as far as this can tell.
    if host_clock <= received and host_clock + 1 > sent:
        return 0
    return round(host_clock + 0.5 - (sent + received) / 2)


def take_postcard(inv: Inventory, host: Host, *, timeout: float = 60.0, script: str | None = None) -> dict:
    """One host, one SSH session, one postcard."""
    card: dict = {"host": host.name, "address": host.address, "ok": False}
    try:
        argv = inv.ssh_argv(host, "sh -s")
    except InventoryError as exc:
        card["error"] = str(exc)
        return card
    sent = time.time()
    try:
        proc = subprocess.run(argv, input=script or script_text(), capture_output=True, text=True, timeout=timeout)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", "timed out after %ss" % timeout
    except OSError as exc:
        rc, out, err = 127, "", str(exc)
    received = time.time()
    card["taken_at"] = datetime.fromtimestamp(received, timezone.utc).strftime(TS_FORMAT)
    card["seconds"] = round(received - sent, 2)
    facts = parse_facts(out)
    if rc != 0 or facts.get("census_end") != "1":
        last = (err.strip().splitlines() or ["the census script did not finish (rc=%d)" % rc])[-1]
        card["error"] = _CONTROL.sub("", last)[:MAX_VALUE]
        return card
    facts.pop("census_end", None)
    skew = _skew(facts, sent, received)
    card.update(ok=True, facts=facts, family=family_of(facts), tier=platform_for(facts).tier, clock_skew_sec=skew,
                uek="uek" in facts.get("kernel_rel", "").lower())
    return card


def take(inv: Inventory, hosts: list[Host], *, forks: int = 8, timeout: float = 60.0) -> list[dict]:
    """Postcards for ``hosts``, in inventory order."""
    script = script_text()  # read once, not once per host
    with ThreadPoolExecutor(max_workers=max(1, min(forks, len(hosts) or 1))) as pool:
        return list(pool.map(lambda h: take_postcard(inv, h, timeout=timeout, script=script), hosts))


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
def _csv_cell(value) -> str:
    text = "" if value is None else str(value)
    # A spreadsheet treats these as the start of a formula. The host chose the text.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_row(card: dict) -> list[str]:
    facts = card.get("facts") or {}
    flat = {**facts, "host": card["host"], "address": card.get("address", ""),
            "answered": "yes" if card.get("ok") else "no", "family": card.get("family", ""),
            "tier": card.get("tier", ""),
            "clock_skew_sec": card.get("clock_skew_sec"), "taken_at": card.get("taken_at", ""),
            "error": card.get("error", "")}
    # Only what the host said needs neutralising. The skew is a number this
    # node worked out, and "-3" must stay a number in a spreadsheet.
    return [("" if flat.get(col) is None else str(flat[col])) if col == "clock_skew_sec" else _csv_cell(flat.get(col))
            for col in CSV_COLUMNS]


def store(cards: list[dict], root: str | Path, stamp: str) -> tuple[Path, Path]:
    """Write the JSONL and its CSV, owner-only. Returns both paths."""
    directory = Path(root) / CENSUS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    for d in (directory, directory.parent):
        try:
            d.chmod(0o700)
        except OSError:
            pass
    jsonl = directory / ("census-%s.jsonl" % stamp)
    table = directory / ("census-%s.csv" % stamp)
    jsonl.write_text("".join(json.dumps(c, sort_keys=True, separators=(",", ":")) + "\n" for c in cards), encoding="utf-8")
    with table.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(csv_row(c) for c in cards)
    jsonl.chmod(0o600)
    table.chmod(0o600)
    return jsonl, table


def fresh_postcards(root: str | Path, *, max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
                    now: datetime | None = None) -> dict[str, dict]:
    """The newest answered postcard per host that is no older than this shift."""
    directory = Path(root) / CENSUS_DIR
    if not directory.is_dir():
        return {}
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=max_age_hours)
    found: dict[str, dict] = {}
    for path in sorted(directory.glob("census-*.jsonl"), reverse=True):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                card = json.loads(line)
                taken = datetime.strptime(card["taken_at"], TS_FORMAT).replace(tzinfo=timezone.utc)
            except (ValueError, KeyError, TypeError):
                continue
            if card.get("ok") and taken >= cutoff and card.get("host") not in found:
                found[card["host"]] = card
    return found
