"""Evidence pack: one HTML file an auditor can open in a browser.

``shiftmule audit pack --change CHG-10482`` gathers every ledger entry stamped
with that change id and writes a single self-contained page: the change id,
each playbook run, its task names, the hosts applied, the hosts skipped and
why, and the Merkle root with an inclusion proof per entry.

What is deliberately not in it: command output, variables, file contents. The
pack is built only from the ledger and the run records, and neither of those
ever held task output.

The ledger is verified first. A pack is never written from a ledger that does
not verify, and a run record whose SHA-256 no longer matches the ledger is
named instead of quoted.
"""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import dataclass, field
from pathlib import Path

from shiftmule import ledger

PACK_DIR = Path(".shiftmule") / "audit" / "packs"
RUNS_DIR = Path(".shiftmule") / "runs"


class PackError(Exception):
    pass


@dataclass(slots=True)
class PackEntry:
    seq: int
    ts: str
    event: dict
    leaf: str
    entry_hash: str
    proof: list[tuple[str, str]]
    run: dict | None = None        # the verified run record, when it is on disk
    run_note: str = ""             # why there is no run record to quote


@dataclass(slots=True)
class Pack:
    change: str
    generated_at: str
    count: int
    merkle_root: str
    head: str
    entries: list[PackEntry] = field(default_factory=list)


def _load_run(root: Path, event: dict) -> tuple[dict | None, str]:
    run_id = str(event.get("run_id", ""))
    if not run_id or "/" in run_id or run_id.startswith("."):
        return None, "no run record is referenced"
    path = root / RUNS_DIR / run_id / "run.json"
    if not path.is_file():
        return None, "run record is no longer on disk (pruned); the ledger entry stands on its own"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != event.get("run_json_sha256"):
        return None, "run record on disk does NOT match the SHA-256 in the ledger; it is not quoted"
    try:
        return json.loads(raw), ""
    except ValueError:
        return None, "run record is not readable JSON"


def gather(change: str, *, root: str | Path = ".", generated_at: str) -> Pack:
    """Everything the pack will say. Raises PackError rather than guess."""
    root = Path(root)
    result = ledger.verify_chain(root)
    if not result.ok:
        raise PackError("the audit ledger does not verify (%s); no pack was written" % result.detail)
    entries = ledger.load_entries(root)
    leaves = [e["leaf"] for e in entries]
    pack = Pack(change=change, generated_at=generated_at, count=len(entries),
                merkle_root=ledger.merkle_root(leaves), head=ledger.head(root))
    for index, entry in enumerate(entries):
        event = entry.get("event") or {}
        if event.get("change") != change:
            continue
        run, note = _load_run(root, event)
        pack.entries.append(PackEntry(seq=entry["seq"], ts=entry["ts"], event=event, leaf=entry["leaf"],
                                      entry_hash=entry["hash"], proof=ledger.inclusion_proof(leaves, index),
                                      run=run, run_note=note))
    if not pack.entries:
        raise PackError("no ledger entry carries change id %r" % change)
    return pack


# ---------------------------------------------------------------------------
# Rendering. Every value that came from a file goes through esc().
# ---------------------------------------------------------------------------
esc = html.escape

_CSS = """
:root{--ink:#1c2330;--mute:#5d6878;--line:#d9dee6;--bg:#f6f7f9;--card:#fff;--ok:#1f7a4d;--warn:#9a5b00;--bad:#a3262b;--accent:#b4531a}
@media (prefers-color-scheme:dark){:root{--ink:#e7eaf0;--mute:#9aa5b5;--line:#2c3441;--bg:#12161c;--card:#1a2029;--ok:#6fd3a0;--warn:#f0b458;--bad:#f08a8f;--accent:#f09a5c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 10px}h3{font-size:15px;margin:18px 0 6px}
.sub{color:var(--mute);margin:0 0 20px}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.stat span{color:var(--mute);font-size:13px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;word-break:break-all}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}.tag{display:inline-block;border:1px solid var(--line);border-radius:4px;padding:0 6px;font-size:12px;color:var(--mute);margin-right:4px}
.wrap{overflow-x:auto}.id{color:var(--accent)}footer{color:var(--mute);font-size:13px;margin-top:32px}
ol.tasks{margin:6px 0 0;padding-left:22px}details summary{cursor:pointer;color:var(--mute)}
"""

_STATUS_CLASS = {"changed": "ok", "ok": "ok", "compliant": "ok", "skipped": "warn", "drift": "warn",
                 "failed": "bad", "unreachable": "bad"}
_STATUS_WORD = {"changed": "applied, changed", "ok": "applied, already correct", "compliant": "compliant",
                "skipped": "skipped", "drift": "drift found", "failed": "FAILED", "unreachable": "UNREACHABLE"}


def _task_names(run: dict) -> list[tuple[str, str, list[str]]]:
    """(name, type, controls) in playbook order, de-duplicated across hosts."""
    seen: list[tuple[str, str, list[str]]] = []
    keys: set[tuple[str, str]] = set()
    for host in run.get("hosts") or []:
        for task in host.get("tasks") or []:
            key = (str(task.get("name")), str(task.get("type")))
            if key not in keys:
                keys.add(key)
                seen.append((key[0], key[1], [str(c) for c in task.get("controls") or []]))
    return seen


def _entry_html(entry: PackEntry) -> str:
    ev = entry.event
    mode = str(ev.get("mode", "apply"))
    title = "%s — %s" % (ev.get("playbook", "?"), {"apply": "apply", "assess": "assessment (read-only)"}.get(mode, mode))
    parts = ['<section class="card"><h3>%s</h3>' % esc(title),
             '<p class="sub">ledger entry <b>#%d</b> · %s · exit code %s</p>' % (entry.seq, esc(entry.ts), esc(str(ev.get("rc", "?"))))]
    if ev.get("needs"):
        parts.append("<p>Contract (<code>needs:</code>): %s</p>" % " ".join('<span class="tag">%s</span>' % esc(str(n)) for n in ev["needs"]))
    if entry.run is not None:
        run = entry.run
        parts.append("<p>Started %s · finished %s</p>" % (esc(str(run.get("started_at", "?"))), esc(str(run.get("finished_at", "?")))))
        tasks = _task_names(run)
        if tasks:
            parts.append("<h3>Tasks</h3><ol class=\"tasks\">")
            for name, kind, controls in tasks:
                tags = "".join(' <span class="tag">%s</span>' % esc(c) for c in controls)
                parts.append("<li>%s <span class=\"tag\">%s</span>%s</li>" % (esc(name), esc(kind), tags))
            parts.append("</ol>")
        parts.append('<h3>Hosts</h3><div class="wrap"><table><tr><th>Host</th><th>Outcome</th><th>Detail</th></tr>')
        for host in run.get("hosts") or []:
            status = str(host.get("status", "?"))
            counts: dict[str, int] = {}
            for task in host.get("tasks") or []:
                counts[str(task.get("status"))] = counts.get(str(task.get("status")), 0) + 1
            detail = str(host.get("note") or ", ".join("%s %d" % (k, v) for k, v in sorted(counts.items())) or "—")
            parts.append('<tr><td class="mono">%s</td><td class="%s">%s</td><td>%s</td></tr>' % (
                esc(str(host.get("host"))), _STATUS_CLASS.get(status, ""), esc(_STATUS_WORD.get(status, status)), esc(detail)))
        parts.append("</table></div>")
    else:
        parts.append('<p class="warn">%s</p>' % esc(entry.run_note))
        applied = ev.get("applied") or []
        skipped = ev.get("skipped") or []
        verb = "applied to" if mode == "apply" else "read"
        parts.append("<p>From the ledger entry itself: %s %d host(s)%s; skipped %d.</p>" % (
            verb, len(applied), (": " + esc(", ".join(map(str, applied)))) if applied else "", len(skipped)))
        if skipped:
            parts.append("<ul>%s</ul>" % "".join("<li><span class=\"mono\">%s</span> — %s</li>" % (
                esc(str(s.get("host"))), esc(str(s.get("why")))) for s in skipped if isinstance(s, dict)))
    proof = "".join("<li><code>%s</code> (%s)</li>" % (esc(sib), "left" if side == "L" else "right") for sib, side in entry.proof)
    parts.append("<details><summary>Proof that this entry is in the ledger</summary>"
                 "<p>Leaf <code>%s</code></p><p>Entry hash <code>%s</code></p>"
                 "<p>Sibling hashes, leaf to root:</p><ol>%s</ol>"
                 "<p>Check it yourself: <code>shiftmule audit prove --seq %d</code></p></details></section>"
                 % (esc(entry.leaf), esc(entry.entry_hash), proof or "<li>none: this is the only entry</li>", entry.seq))
    return "".join(parts)


def render(pack: Pack) -> str:
    applied: set[str] = set()
    skipped: dict[str, str] = {}
    failed: set[str] = set()
    playbooks: list[str] = []
    for entry in pack.entries:
        ev = entry.event
        if str(ev.get("playbook")) not in playbooks:
            playbooks.append(str(ev.get("playbook")))
        if ev.get("mode", "apply") != "apply":
            continue
        applied.update(str(h) for h in ev.get("applied") or [])
        failed.update(str(h) for h in ev.get("failed") or [])
        for item in ev.get("skipped") or []:
            if isinstance(item, dict):
                skipped[str(item.get("host"))] = str(item.get("why"))
    # A host that a later run under the same change did apply is no longer "skipped".
    for host in applied:
        skipped.pop(host, None)
    stats = (("Hosts applied", len(applied), "ok"), ("Hosts skipped", len(skipped), "warn" if skipped else ""),
             ("Hosts failed", len(failed), "bad" if failed else ""), ("Ledger entries", len(pack.entries), ""))
    out = ["<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">",
           "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
           "<title>Evidence pack %s</title><style>%s</style></head><body><main>" % (esc(pack.change), _CSS),
           "<h1>Evidence pack <span class=\"id\">%s</span></h1>" % esc(pack.change),
           "<p class=\"sub\">Playbook%s: %s · generated %s by ShiftMule</p>" % (
               "s" if len(playbooks) != 1 else "", esc(", ".join(playbooks)), esc(pack.generated_at)),
           "<div class=\"card grid\">"]
    for label, value, cls in stats:
        out.append("<div class=\"stat\"><b class=\"%s\">%d</b><span>%s</span></div>" % (cls, value, esc(label)))
    out.append("</div>")
    if skipped:
        out.append("<h2>Hosts skipped, and why</h2><div class=\"card wrap\"><table><tr><th>Host</th><th>Reason</th></tr>")
        for host in sorted(skipped):
            out.append("<tr><td class=\"mono\">%s</td><td>%s</td></tr>" % (esc(host), esc(skipped[host])))
        out.append("</table><p class=\"sub\">A skipped host was not contacted for the change. Nothing was run on it.</p></div>")
    out.append("<h2>What was run</h2>")
    out.extend(_entry_html(e) for e in pack.entries)
    out.append("<h2>Integrity</h2><div class=\"card\">"
               "<p class=\"ok\">The audit ledger verified when this pack was written: %d entr%s, hash chain intact.</p>"
               "<p>Merkle root <code>%s</code></p><p>Chain head <code>%s</code></p>"
               "<p>Anyone with the ledger can repeat the check: <code>shiftmule audit verify</code></p></div>"
               % (pack.count, "y" if pack.count == 1 else "ies", esc(pack.merkle_root), esc(pack.head)))
    out.append("<footer>This page holds names, outcomes and hashes. It holds no command output, no variables "
               "and no file contents: ShiftMule does not record them.</footer></main></body></html>\n")
    return "".join(out)


def write(pack: Pack, *, root: str | Path = ".", out: str | Path | None = None) -> Path:
    path = Path(out) if out else Path(root) / PACK_DIR / ("%s.html" % pack.change)
    path.parent.mkdir(parents=True, exist_ok=True)
    if out is None:
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    path.write_text(render(pack), encoding="utf-8")
    path.chmod(0o600)
    return path
