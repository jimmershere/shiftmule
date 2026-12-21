"""Playbooks: load, lint and run an ordered list of tasks against a set of hosts.

A playbook is one YAML file an operator can read top to bottom::

    name: web-release
    hosts: web                      # inventory pattern, or inline host mappings
    vars: {release: "2026.12"}
    tasks:
      - name: push the build
        sync: {src: ./dist/, dest: /srv/app, delete: true}
      - name: restart
        shell: systemctl restart app
        become: true

Contract:

* **Dry run is the default.** Without ``--apply`` no socket is opened; every
  command is printed as the exact argv that would run.
* **Agentless.** Targets need ``sshd``, ``rsync`` and a POSIX shell. Nothing is
  installed to support ShiftMule itself. A Solaris 11.4 or illumos host whose
  census shows no rsync is copied to with tar over ssh instead
  (:mod:`shiftmule.playbook.tarcopy`).
* ``become: true`` means ``sudo -n``. A password is never typed or stored.
* ``needs:`` is optional. When a playbook lists the commands it relies on, a
  host that lacks one is skipped and named, and the others still run
  (:mod:`shiftmule.yard.contract`). Without ``needs:`` nothing changes.
* **Honest counting.** ``shell`` cannot know whether it changed anything, so it
  reports ``ran`` unless the task says so with ``changed_when``.
* **Resources describe state.** ``file``, ``line``, ``sysctl``, ``service``,
  ``package``, ``user``, ``group`` and ``mount`` probe first and change only
  what differs. ``--assess`` runs the probes alone: it connects, reads, and
  reports each resource as compliant or drifted without changing anything.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone

import yaml

from . import tarcopy
from .inventory import Host, Inventory, InventoryError
from .resources import RESOURCE_TYPES, lint_controls, lint_resource, parse_state, plan_resource
from .template import _TMPL_RE, TemplateError, coerce_scalar, parse_expr, render, render_deep, stringify
from shiftmule.yard.contract import lint_needs
from shiftmule.yard.ladders import sync_method

ACTION_TYPES = ("sync", "shell", "local", "fetch", "pause", "debug")
TASK_TYPES = ACTION_TYPES + RESOURCE_TYPES
TASK_ATTRS = ("name", "register", "become", "ignore_errors", "when", "timeout", "changed_when", "controls")
HOST_KEYS = ("name", "address", "user", "port", "jump", "identity", "certificate", "host_key_checking")
TOP_KEYS = ("name", "description", "needs", "hosts", "vars", "tasks")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
BUILTIN_NAMES = {"host", "now"}
EX_DRIFT = 3  # --assess found at least one resource that is not as described
EX_CONTRACT = 4  # hosts were refused by the contract (all of them, or any under --strict-contract)

SUDO_HINTS = ("password is required", "no tty present", "a terminal is required",
              "not allowed to execute", "may not run sudo")


class LintError(Exception):
    pass


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _colours(stream) -> dict:
    if stream.isatty() and not os.environ.get("NO_COLOR"):
        return {"rst": "\033[0m", "dim": "\033[2m", "bld": "\033[1m", "red": "\033[31m",
                "grn": "\033[32m", "yel": "\033[33m", "cyn": "\033[36m", "blu": "\033[34m"}
    return dict.fromkeys(("rst", "dim", "bld", "red", "grn", "yel", "cyn", "blu"), "")


class Sink:
    """Where a host's output goes.

    Direct for a serial run. With ``--forks`` each host buffers its lines and
    flushes them as one block when it finishes, so parallel hosts never
    interleave mid-task.
    """

    _lock = threading.Lock()

    def __init__(self, quiet: bool = False, buffered: bool = False) -> None:
        self.quiet = quiet
        self.buffered = buffered
        self.lines: list[str] = []
        self.c = _colours(sys.stdout)

    def log(self, msg: str = "") -> None:
        if self.quiet:
            return
        if self.buffered:
            self.lines.append(msg)
        else:
            sys.stdout.write(msg + "\n")
            sys.stdout.flush()

    def flush(self) -> None:
        if self.buffered and self.lines:
            with Sink._lock:
                sys.stdout.write("\n".join(self.lines) + "\n")
                sys.stdout.flush()
            self.lines = []

    def info(self, msg): self.log("%s  ·%s %s" % (self.c["blu"], self.c["rst"], msg))
    def ok(self, msg): self.log("%s  ✔%s %s" % (self.c["grn"], self.c["rst"], msg))
    def warn(self, msg): self.log("%s  ▲%s %s" % (self.c["yel"], self.c["rst"], msg))
    def err(self, msg): self.log("%s  ✘%s %s" % (self.c["red"], self.c["rst"], msg))
    def skip(self, msg): self.log("%s  ~ %s%s" % (self.c["dim"], msg, self.c["rst"]))
    def dry(self, msg): self.log("%s  [dry-run]%s %s" % (self.c["yel"], self.c["rst"], msg))
    def head1(self, msg): self.log("\n%s%s══ %s %s" % (self.c["bld"], self.c["cyn"], msg, self.c["rst"]))
    def head2(self, msg): self.log("%s── %s%s" % (self.c["bld"], msg, self.c["rst"]))
    def out(self, line): self.log("      " + line)


# ---------------------------------------------------------------------------
# Loading + lint
# ---------------------------------------------------------------------------
def load_playbook(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    except FileNotFoundError:
        raise LintError("no such playbook: %s" % path)
    except yaml.YAMLError as exc:
        raise LintError("YAML parse error in %s: %s" % (path, exc))
    if not isinstance(doc, dict):
        raise LintError("%s: top level must be a mapping" % path)
    return doc


def _check_templates(obj, where: str, problems: list[str]) -> None:
    """Parse every ``{{ expr }}`` under obj. Parse errors are fatal; unknown
    names are not, because they may legitimately arrive via --var or the env."""
    if isinstance(obj, str):
        if "{%" in obj:
            problems.append("%s: Jinja statement blocks ({%% ... %%}) are not supported; "
                            "only {{ expression }} is understood" % where)
        if obj.count("{{") != obj.count("}}"):
            problems.append("%s: unbalanced {{ }} in %r" % (where, obj))
        for m in _TMPL_RE.finditer(obj):
            body = m.group(1).strip()
            if not body:
                problems.append("%s: empty expression '{{ }}'" % where)
                continue
            try:
                parse_expr(body)
            except TemplateError as exc:
                problems.append("%s: %s" % (where, exc))
    elif isinstance(obj, list):
        for i, o in enumerate(obj):
            _check_templates(o, "%s[%d]" % (where, i), problems)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _check_templates(v, "%s.%s" % (where, k), problems)


def _mapping_keys(problems: list[str], where: str, body, allowed: tuple, required: tuple = ()) -> bool:
    if not isinstance(body, dict):
        problems.append("%s must be a mapping" % where)
        return False
    for key in body:
        if key not in allowed:
            problems.append("%s: unknown key %r (allowed: %s)" % (where, key, ", ".join(allowed)))
    for key in required:
        if not body.get(key):
            problems.append("%s: %r is required" % (where, key))
    return True


def lint_playbook(doc: dict, path: str, inventory: Inventory | None = None) -> tuple[list[str], list[str]]:
    """Return ``(problems, notes)``. Non-empty problems == lint failure."""
    problems: list[str] = []
    notes: list[str] = []

    for key in doc:
        if key not in TOP_KEYS:
            problems.append("top level: unknown key %r (allowed: %s)" % (key, ", ".join(TOP_KEYS)))
    if not doc.get("name"):
        problems.append("top level: 'name' is required")

    hosts = doc.get("hosts")
    if isinstance(hosts, str):
        hosts = [hosts]
    if not isinstance(hosts, list) or not hosts:
        problems.append("hosts: must be an inventory pattern (e.g. 'all', 'web') or a non-empty list")
        hosts = []
    for i, h in enumerate(hosts):
        w = "hosts[%d]" % i
        if isinstance(h, str):
            if "{{" in h:
                continue
            if inventory is None or not inventory.hosts:
                problems.append("%s: %r is an inventory pattern but no inventory was found "
                                "(create inventory.yml, or pass --inventory)" % (w, h))
            else:
                try:
                    inventory.select(h)
                except InventoryError as exc:
                    problems.append("%s: %s" % (w, exc))
            continue
        if _mapping_keys(problems, w, h, HOST_KEYS, ("name",)):
            if not h.get("address") and not (inventory and h.get("name") in inventory.hosts):
                problems.append("%s: 'address' is required for a host that is not in the inventory" % w)

    if "vars" in doc and not isinstance(doc["vars"], dict):
        problems.append("vars: must be a mapping")
    if "needs" in doc:
        problems.extend(lint_needs(doc["needs"]))

    tasks = doc.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        problems.append("tasks: must be a non-empty list")
        tasks = []
    for i, t in enumerate(tasks):
        w = "tasks[%d]" % i
        if not isinstance(t, dict):
            problems.append("%s: must be a mapping" % w)
            continue
        if t.get("name"):
            w = "tasks[%d] (%s)" % (i, t["name"])
        kinds = [k for k in t if k in TASK_TYPES]
        for key in t:
            if key not in TASK_TYPES and key not in TASK_ATTRS:
                problems.append("%s: unknown key %r (task types: %s; attrs: %s)"
                                % (w, key, ", ".join(TASK_TYPES), ", ".join(TASK_ATTRS)))
        if len(kinds) != 1:
            problems.append("%s: expected exactly one task type, found %s" % (w, ", ".join(kinds) if kinds else "none"))
            continue
        kind, body = kinds[0], t[kinds[0]]
        if "register" in t and not (isinstance(t["register"], str) and IDENT_RE.match(t["register"])):
            problems.append("%s: register must be a bare identifier" % w)
        for flag in ("become", "ignore_errors"):
            if flag in t and not isinstance(t[flag], bool):
                problems.append("%s: %s must be true or false" % (w, flag))

        if kind in ("shell", "local"):
            if not isinstance(body, str) or not body.strip():
                problems.append("%s: %s must be a non-empty string" % (w, kind))
            if kind == "local":
                if t.get("become"):
                    problems.append("%s: local does not support become (it runs on the control node as you)" % w)
                notes.append("%s: runs on the CONTROL NODE, once per host, not on the target" % w)
        elif kind == "sync":
            if _mapping_keys(problems, "%s: sync" % w, body, ("src", "dest", "exclude", "delete"), ("src", "dest")):
                if "exclude" in body and not isinstance(body["exclude"], list):
                    problems.append("%s: sync: exclude must be a list" % w)
                if "delete" in body and not isinstance(body["delete"], bool):
                    problems.append("%s: sync: delete must be true or false" % w)
                if body.get("delete") is True:
                    notes.append("%s: delete: true removes files on the target that are absent from the source "
                                 "— never point it at a host holding the only copy" % w)
        elif kind == "fetch":
            if _mapping_keys(problems, "%s: fetch" % w, body, ("src", "dest"), ("src", "dest")):
                src = body.get("src", "")
                if isinstance(src, str) and src.startswith(("stdout:", "stderr:")):
                    reg = src.split(":", 1)[1]
                    if reg not in [x.get("register") for x in tasks if isinstance(x, dict)]:
                        problems.append("%s: fetch: %s refers to a register no task defines" % (w, src))
        elif kind == "pause":
            _mapping_keys(problems, "%s: pause" % w, body, ("prompt", "when"))
        elif kind == "debug":
            if isinstance(body, dict):
                _mapping_keys(problems, "%s: debug" % w, body, ("msg",), ("msg",))
            elif not isinstance(body, str):
                problems.append("%s: debug must be a mapping with 'msg', or a string" % w)
        elif kind in RESOURCE_TYPES:
            lint_resource(kind, problems, notes, w, body, t)
        if "controls" in t:
            lint_controls(problems, w, t["controls"])

    _check_templates(doc, os.path.basename(path), problems)

    registers = {t.get("register") for t in tasks if isinstance(t, dict) and t.get("register")}
    free = sorted(free_names(doc) - set((doc.get("vars") or {}).keys()) - registers - BUILTIN_NAMES)
    for name in free:
        notes.append("variable {{ %s }} is not defined in vars: — supply it with --var %s=... or export %s"
                     % (name, name, name))
    return problems, notes


def free_names(obj, acc=None, guarded=None) -> set:
    """Every bare name referenced by any expression, minus the ones guarded by
    ``| default(...)`` (those are legitimately optional)."""
    top = acc is None
    acc = set() if acc is None else acc
    guarded = set() if guarded is None else guarded
    if isinstance(obj, str):
        for m in _TMPL_RE.finditer(obj):
            try:
                _walk_names(parse_expr(m.group(1).strip()), acc, guarded)
            except TemplateError:
                pass
    elif isinstance(obj, list):
        for o in obj:
            free_names(o, acc, guarded)
    elif isinstance(obj, dict):
        for v in obj.values():
            free_names(v, acc, guarded)
    return (acc - guarded) if top else acc


def _walk_names(node, acc: set, guarded: set) -> None:
    if not isinstance(node, tuple):
        return
    if node[0] == "name":
        acc.add(node[1])
        return
    if node[0] == "filter" and node[1] in ("default", "d") and node[2][0] == "name":
        guarded.add(node[2][1])
    for part in node[1:]:
        if isinstance(part, tuple):
            _walk_names(part, acc, guarded)
        elif isinstance(part, list):
            for p in part:
                _walk_names(p, acc, guarded)


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def shown(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


def capture(argv: list[str], timeout: float | None = None) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "shiftmule: timed out after %ss" % timeout
    except OSError as exc:
        return 127, "", "shiftmule: %s" % exc


@dataclass(slots=True)
class TaskResult:
    name: str
    kind: str
    status: str  # changed | ran | ok | skipped | planned | failed | ignored | compliant | drift | unchecked
    rc: int = 0
    seconds: float = 0.0
    controls: tuple = ()


@dataclass(slots=True)
class HostResult:
    host: str
    status: str = "ok"  # ok | changed | failed | unreachable | planned | compliant | drift | skipped
    tasks: list[TaskResult] = field(default_factory=list)
    note: str = ""      # for a skipped host: why (e.g. "missing rsync, systemctl")

    def count(self, status: str) -> int:
        return sum(1 for t in self.tasks if t.status == status)


class Runner:
    def __init__(self, doc: dict, path: str, *, inventory: Inventory | None = None, cli_vars: dict | None = None,
                 apply_mode: bool = False, assume_yes: bool = False, quiet: bool = False,
                 assess: bool = False, change: str | None = None) -> None:
        self.doc = doc
        self.path = path
        self.inventory = inventory or Inventory()
        self.cli_vars = cli_vars or {}
        self.apply = apply_mode
        self.assess = assess and not apply_mode
        self.yes = assume_yes
        self.quiet = quiet
        self.now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.results: list[HostResult] = []
        self.change = change
        # host name -> why the contract refused it. Set by the caller before run().
        self.refused: dict[str, str] = {}
        # host name -> census facts, from a fresh postcard. Set by the caller.
        # A host that is not in here is driven exactly as it always was.
        self.facts: dict[str, dict] = {}

    # -- context ------------------------------------------------------------
    def base_ctx(self) -> dict:
        """env < playbook vars < --var. Registers and builtins are layered on
        top per host and cannot be shadowed."""
        ctx = {k: coerce_scalar(v) for k, v in os.environ.items() if IDENT_RE.match(k)}
        ctx.update(self.doc.get("vars") or {})
        ctx.update(self.cli_vars)
        ctx["now"] = self.now
        return ctx

    def hosts(self, limit: str | None = None) -> list[Host]:
        ctx = self.base_ctx()
        entries = self.doc.get("hosts") or []
        if isinstance(entries, str):
            entries = [entries]
        out: list[Host] = []
        for h in entries:
            if isinstance(h, str):
                found = self.inventory.select(str(render(h, ctx, "hosts")))
            else:
                raw = {k: render(v, ctx, "hosts.%s" % k) for k, v in h.items() if k != "name"}
                name = str(render(h.get("name"), ctx, "hosts.name"))
                if name in self.inventory.hosts and not raw:
                    found = [self.inventory.hosts[name]]
                else:
                    found = [self.inventory.make_host(name, raw)]
            for host in found:
                if host.name not in [o.name for o in out]:
                    out.append(host)
        if limit:
            out = [h for h in out if self._limited(h, limit)]
        return out

    def _limited(self, host: Host, limit: str) -> bool:
        """Does ``--limit`` keep this host? Same pattern rules as ``hosts:`` —
        name, group (wherever the inventory declares it), glob, ``all``."""
        for want in (p.strip() for p in limit.split(",")):
            if not want:
                continue
            if want in ("all", "*") or want == host.name or want in host.groups:
                return True
            if host.name in self.inventory.groups.get(want, ()):
                return True
            if fnmatch.fnmatchcase(host.name, want):
                return True
        return False

    # -- process helpers ----------------------------------------------------
    def remote(self, host: Host, command: str, become: bool, sink: Sink, timeout=None) -> tuple[int, str, str]:
        """Run ``command`` on the target through a single ssh invocation.

        ``become`` wraps the WHOLE command in ``sudo -n bash -c``, so a command
        that already contains its own ``sudo`` still works.
        """
        rc, out, errout = capture(self.remote_argv(host, command, become), timeout=timeout)
        if become and rc != 0 and any(h in errout.lower() for h in SUDO_HINTS):
            sink.err("passwordless sudo is not configured for %s." % host.target)
            sink.err("  ShiftMule never types a password. On the target, run once:")
            sink.err("    echo '%s ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/90-shiftmule-%s" % (host.user, host.user))
            sink.err("    sudo chmod 0440 /etc/sudoers.d/90-shiftmule-%s" % host.user)
        return rc, out, errout

    def remote_argv(self, host: Host, command: str, become: bool) -> list[str]:
        # bash, as always, unless the census says this host has none: then the
        # system shell. ShiftMule's own scripts are POSIX and run under either.
        shell = "sh" if self.facts.get(host.name, {}).get("has_bash") == "no" else "bash"
        inner = "%s -c %s" % (shell, shlex.quote(command))
        if become:
            inner = "sudo -n " + inner
        return self.inventory.ssh_argv(host, inner)

    def reachable(self, host: Host, sink: Sink) -> bool:
        rc, _, errout = capture(self.inventory.ssh_argv(host, "true"), timeout=45)
        if rc != 0:
            last = (errout.strip().splitlines() or ["ssh exited %d" % rc])[-1]
            sink.err("%s (%s) unreachable: %s" % (host.name, host.target, last))
            sink.err("  diagnose with: shiftmule ping %s" % host.name)
        return rc == 0

    # -- per-host loop ------------------------------------------------------
    def run_host(self, host: Host, sink: Sink) -> HostResult:
        result = HostResult(host=host.name)
        route = self.inventory.route(host)
        sink.head1("%s  %s%s" % (host.name, host.target, "  via %s" % route if host.jump else ""))
        if (self.apply or self.assess) and not self.reachable(host, sink):
            result.status = "unreachable"
            return result
        ctx = self.base_ctx()
        ctx["host"] = host.as_context()
        for i, task in enumerate(self.doc.get("tasks") or []):
            kind = [k for k in task if k in TASK_TYPES][0]
            label = task.get("name") or "%s task %d" % (kind, i + 1)
            where = "tasks[%d] (%s)" % (i, label)
            controls = tuple(task.get("controls") or ())
            started = time.monotonic()
            try:
                if not self.gate(task, ctx, where):
                    sink.skip("%s (when is false)" % label)
                    result.tasks.append(TaskResult(label, kind, "skipped", controls=controls))
                    continue
                if self.assess and kind not in RESOURCE_TYPES:
                    sink.skip("%s (%s is an action, not a resource: not assessed)" % (label, kind))
                    self.record(task, ctx, 0, "", "", dry_run=True)
                    result.tasks.append(TaskResult(label, kind, "unchecked", controls=controls))
                    continue
                sink.head2(label + ("  %s[%s]%s" % (sink.c["dim"], ", ".join(controls), sink.c["rst"]) if controls else ""))
                body = render_deep(task[kind], ctx, where)
                timeout = task.get("timeout")
                if timeout is not None:
                    timeout = int(render(timeout, ctx, where + ".timeout"))
                handler = self.task_resource if kind in RESOURCE_TYPES else getattr(self, "task_" + kind)
                rc, status = handler(body, task, ctx, host, timeout, bool(task.get("become")), label, sink)
                if rc == 0 and status in ("ran", "ok") and "changed_when" in task and self.apply:
                    status = "changed" if render(task["changed_when"], ctx, where + ".changed_when") else "ok"
            except TemplateError as exc:
                sink.err("%s: %s" % (label, exc))
                rc, status = 1, "failed"
            seconds = round(time.monotonic() - started, 2)
            if rc != 0:
                if task.get("ignore_errors"):
                    sink.warn("%s failed (rc=%s) — ignore_errors: true, continuing" % (label, rc))
                    result.tasks.append(TaskResult(label, kind, "ignored", rc, seconds, controls))
                    continue
                sink.err("%s failed (rc=%s) — stopping this host" % (label, rc))
                result.tasks.append(TaskResult(label, kind, "failed", rc, seconds, controls))
                result.status = "failed"
                return result
            result.tasks.append(TaskResult(label, kind, status, rc, seconds, controls))
        if self.assess:
            result.status = "drift" if result.count("drift") else "compliant"
        elif not self.apply:
            result.status = "planned"
        elif result.count("changed"):
            result.status = "changed"
        return result

    def gate(self, task: dict, ctx: dict, where: str) -> bool:
        cond = task.get("when")
        if cond is None and isinstance(task.get("pause"), dict):
            cond = task["pause"].get("when")
        return True if cond is None else bool(render(cond, ctx, where + ".when"))

    @staticmethod
    def record(task: dict, ctx: dict, rc: int, out: str, errout: str, dry_run: bool = False) -> None:
        reg = task.get("register")
        if reg:
            ctx[reg] = {"rc": rc,
                        "stdout": "<dry-run>" if dry_run else out.strip(),
                        "stderr": "<dry-run>" if dry_run else errout.strip()}

    @staticmethod
    def _tail_err(sink: Sink, text: str) -> None:
        for line in text.strip().splitlines()[:10]:
            sink.out(line)

    # -- tasks: each returns (rc, status) -----------------------------------
    def task_shell(self, body, task, ctx, host, timeout, become, label, sink):
        if not self.apply:
            sink.dry(shown(self.remote_argv(host, body, become)))
            self.record(task, ctx, 0, "", "", dry_run=True)
            return 0, "planned"
        sink.info("$ %s" % body)
        rc, out, errout = self.remote(host, body, become, sink, timeout)
        self.record(task, ctx, rc, out, errout)
        for line in out.strip().splitlines():
            sink.out(line)
        if rc == 0:
            sink.ok("%s (rc=0)" % label)
        else:
            self._tail_err(sink, errout)
        return rc, "ran"

    def task_local(self, body, task, ctx, host, timeout, become, label, sink):
        argv = ["bash", "-c", body]
        if not self.apply:
            sink.dry("on control node: " + shown(argv))
            self.record(task, ctx, 0, "", "", dry_run=True)
            return 0, "planned"
        sink.info("(control node) $ %s" % body)
        rc, out, errout = capture(argv, timeout=timeout)
        self.record(task, ctx, rc, out, errout)
        for line in out.strip().splitlines():
            sink.out(line)
        if rc == 0:
            sink.ok("%s (rc=0)" % label)
        else:
            self._tail_err(sink, errout)
        return rc, "ran"

    def task_sync(self, body, task, ctx, host, timeout, become, label, sink):
        if sync_method(self.facts.get(host.name)) == "tar":
            return self.sync_by_tar(body, host, timeout, become, sink)
        argv = ["rsync", "-a", "--human-readable", "--itemize-changes"]
        for pattern in body.get("exclude") or []:
            argv += ["--exclude", str(pattern)]
        if body.get("delete"):
            argv.append("--delete")
        if become:
            # The remote end of rsync runs as the login user unless told otherwise.
            argv += ["--rsync-path", "sudo -n rsync"]
        argv += ["-e", self.inventory.rsync_transport(host), body["src"], "%s:%s" % (host.target, body["dest"])]
        if not self.apply:
            sink.dry(shown(argv))
            return 0, "planned"
        rc, out, errout = capture(argv, timeout=timeout)
        if rc != 0:
            self._tail_err(sink, errout or out)
            self._no_rsync_hint(sink, host, errout)
            return rc, "failed"
        moved = [ln for ln in out.splitlines() if ln.strip()]
        if moved:
            sink.ok("synced %s -> %s:%s (%d item(s) changed)" % (body["src"], host.name, body["dest"], len(moved)))
            return 0, "changed"
        sink.skip("%s -> %s:%s already in sync" % (body["src"], host.name, body["dest"]))
        return 0, "ok"

    @staticmethod
    def _no_rsync_hint(sink: Sink, host: Host, errout: str) -> None:
        """rsync on the control node says so when the far end has no rsync."""
        text = errout.lower()
        if "rsync: command not found" in text or "rsync: not found" in text or "rsync: no such file" in text:
            sink.err("  %s has no rsync. Take a census (`shiftmule yard census %s`) and re-run: on Solaris 11.4 and "
                     "illumos ShiftMule then copies with tar over ssh. Elsewhere, install rsync on the host." % (host.name, host.name))

    def sync_by_tar(self, body, host, timeout, become, sink):
        """``sync`` to a host whose census shows no rsync. See :mod:`tarcopy`."""
        src, dest = body["src"], body["dest"]
        if body.get("delete"):
            sink.err("sync: delete: true needs rsync on %s; the tar copy never removes a file. "
                     "Install rsync there, or drop delete." % host.name)
            return 1, "failed"
        via = shown(self.remote_argv(host, "tar xpof -", become))
        if not self.apply:
            sink.dry("tar copy %s -> %s:%s  (the census shows no rsync on this host)" % (src, host.name, dest))
            sink.dry("  compares SHA-256 on both sides, then sends only what differs through: %s" % via)
            return 0, "planned"
        try:
            listing = tarcopy.list_local(src, body.get("exclude"), timeout)
            outcome = tarcopy.copy(listing, dest, lambda script: self.remote_argv(host, script, become), timeout)
        except tarcopy.CopyError as exc:
            sink.err("sync: %s" % exc)
            return 1, "failed"
        if outcome.sent:
            sink.ok("copied %s -> %s:%s with tar (%d of %d item(s) sent, each checked with %s)"
                    % (src, host.name, dest, outcome.sent, outcome.checked, outcome.tool))
            return 0, "changed"
        sink.skip("%s -> %s:%s already in sync (%d item(s) compared with %s)" % (src, host.name, dest, outcome.checked, outcome.tool))
        return 0, "ok"

    def task_fetch(self, body, task, ctx, host, timeout, become, label, sink):
        src, dest = body["src"], body["dest"]
        if isinstance(src, str) and src.startswith(("stdout:", "stderr:")):
            stream, reg = src.split(":", 1)
            if not self.apply:
                sink.dry("write %s from register %s.%s" % (dest, reg, stream))
                return 0, "planned"
            if not isinstance(ctx.get(reg), dict):
                sink.err("fetch: register %r has not been set by any earlier task" % reg)
                return 1, "failed"
            content = ctx[reg].get(stream, "")
            os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
            with open(dest, "w", encoding="utf-8") as fh:
                fh.write(content + ("\n" if content and not content.endswith("\n") else ""))
            sink.ok("wrote %s (%d bytes from %s.%s)" % (dest, len(content), reg, stream))
            return 0, "changed"
        if sync_method(self.facts.get(host.name)) == "tar":
            # No rsync on the host: one regular file comes back through cat.
            if not self.apply:
                sink.dry("fetch %s:%s -> %s through: %s" % (host.name, src, dest, shown(self.remote_argv(host, "cat", False))))
                return 0, "planned"
            try:
                written, size = tarcopy.fetch_file(lambda script: self.remote_argv(host, script, become), src, dest, timeout)
            except tarcopy.CopyError as exc:
                sink.err("fetch: %s" % exc)
                return 1, "failed"
            sink.ok("fetched %s:%s -> %s (%d bytes)" % (host.name, src, written, size))
            return 0, "changed"
        argv = ["rsync", "-a", "-e", self.inventory.rsync_transport(host), "%s:%s" % (host.target, src), dest]
        if not self.apply:
            sink.dry(shown(argv))
            return 0, "planned"
        os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
        rc, out, errout = capture(argv, timeout=timeout)
        if rc == 0:
            sink.ok("fetched %s:%s -> %s" % (host.name, src, dest))
            return 0, "changed"
        self._tail_err(sink, errout or out)
        self._no_rsync_hint(sink, host, errout)
        return rc, "failed"

    def task_resource(self, body, task, ctx, host, timeout, become, label, sink):
        """Probe; in --assess report; in --apply change only what differs and
        probe again to prove it."""
        kind = [k for k in task if k in RESOURCE_TYPES][0]
        plan = plan_resource(kind, body, host)
        probe_become = become if plan.probe_become is None else plan.probe_become
        enforce_become = become if plan.enforce_become is None else plan.enforce_become
        sudo = " (sudo)" if enforce_become else ""
        if plan.refuse:
            sink.err(plan.refuse)
            return 1, "failed"
        if not (self.apply or self.assess):
            sink.dry("%s: ensure %s" % (kind, plan.want))
            sink.dry("  reads the current state first; changes%s only what differs. "
                     "See it without changing anything: --assess" % sudo)
            self.record(task, ctx, 0, "", "", dry_run=True)
            return 0, "planned"
        rc, out, errout = self.remote(host, plan.probe, probe_become, sink, timeout)
        state, why = parse_state(out) if rc == 0 else ("error", "")
        if state == "error":
            self._tail_err(sink, errout or why)
            return rc or 1, "failed"
        if state == "ok":
            sink.ok("%s: %s (%s)" % (kind, plan.want, "compliant" if self.assess else "already correct"))
            return 0, "compliant" if self.assess else "ok"
        if self.assess:
            sink.warn("%s: %s — DRIFT: %s" % (kind, plan.want, why))
            return 0, "drift"
        sink.info("%s: %s — was: %s" % (kind, plan.want, why))
        rc, out, errout = self.remote(host, plan.enforce, enforce_become, sink, timeout)
        self.record(task, ctx, rc, out, errout)
        if rc != 0:
            self._tail_err(sink, errout or out)
            return rc, "failed"
        rc, out, errout = self.remote(host, plan.probe, probe_become, sink, timeout)
        state, why = parse_state(out) if rc == 0 else ("error", errout.strip())
        if state != "ok":
            sink.err("%s: still not as described after the change: %s" % (kind, why))
            return rc or 1, "failed"
        sink.ok("%s: %s (changed)" % (kind, plan.want))
        return 0, "changed"

    def task_pause(self, body, task, ctx, host, timeout, become, label, sink):
        prompt = (body.get("prompt") if isinstance(body, dict) else str(body)) or "Continue?"
        if not self.apply:
            sink.dry("pause: would ask — %s" % prompt)
            return 0, "planned"
        if self.yes:
            sink.skip("pause: %s (auto-approved by --yes)" % prompt)
            return 0, "skipped"
        if not sys.stdin.isatty():
            sink.err("pause: not a tty and --yes not given; refusing: %s" % prompt)
            return 1, "failed"
        sink.flush()
        try:
            reply = input("  ? %s [y/N] " % prompt)
        except EOFError:
            reply = ""
        if reply.strip().lower() in ("y", "yes"):
            return 0, "ok"
        sink.err("pause: declined at the gate — stopping")
        return 1, "failed"

    def task_debug(self, body, task, ctx, host, timeout, become, label, sink):
        msg = body.get("msg") if isinstance(body, dict) else body
        for line in stringify(msg).rstrip("\n").splitlines():
            sink.info(line)
        return 0, "ok"

    # -- whole run ----------------------------------------------------------
    def has_interactive_pause(self) -> bool:
        return self.apply and not self.yes and any("pause" in t for t in self.doc.get("tasks") or [] if isinstance(t, dict))

    def run(self, hosts: list[Host], forks: int = 1) -> int:
        """Run every host; return 0 only if none failed or was unreachable."""
        forks = max(1, min(forks, len(hosts) or 1))
        if forks > 1 and self.has_interactive_pause():
            Sink(self.quiet).warn("this playbook pauses for a human; running hosts one at a time (use --yes for --forks)")
            forks = 1

        def one(host: Host) -> HostResult:
            sink = Sink(self.quiet, buffered=forks > 1)
            if host.name in self.refused:
                # Refused by the contract: named, not contacted, not a failure.
                sink.head1("%s  %s" % (host.name, host.target))
                sink.skip("skipped — %s. Nothing was run on this host." % self.refused[host.name])
                sink.flush()
                return HostResult(host=host.name, status="skipped", note=self.refused[host.name])
            try:
                result = self.run_host(host, sink)
            except (TemplateError, InventoryError) as exc:
                sink.err("%s: %s" % (host.name, exc))
                result = HostResult(host=host.name, status="failed")
            sink.flush()
            return result

        if forks == 1:
            self.results = [one(h) for h in hosts]
        else:
            with ThreadPoolExecutor(max_workers=forks) as pool:
                self.results = list(pool.map(one, hosts))
        if any(r.status in ("failed", "unreachable") for r in self.results):
            return 1
        return EX_DRIFT if any(r.status == "drift" for r in self.results) else 0

    def summary(self) -> None:
        sink = Sink(self.quiet)
        c = sink.c
        sink.head2("Summary")
        glyphs = {"ok": c["grn"] + "✔", "changed": c["yel"] + "✔", "planned": c["blu"] + "·",
                  "failed": c["red"] + "✘", "unreachable": c["red"] + "✘",
                  "compliant": c["grn"] + "✔", "drift": c["yel"] + "▲", "skipped": c["dim"] + "~"}
        for r in self.results:
            if r.status == "skipped":
                detail = r.note
            elif self.assess:
                detail = "compliant=%d drift=%d not-assessed=%d skipped=%d failed=%d" % (
                    r.count("compliant"), r.count("drift"), r.count("unchecked"), r.count("skipped"), r.count("failed"))
            elif self.apply:
                detail = "changed=%d ran=%d ok=%d skipped=%d ignored=%d failed=%d" % (
                    r.count("changed"), r.count("ran"), r.count("ok"), r.count("skipped"), r.count("ignored"), r.count("failed"))
            else:
                detail = "would run=%d skipped=%d" % (r.count("planned"), r.count("skipped"))
            sink.log("  %s%s %-16s %-11s %s" % (glyphs[r.status], c["rst"], r.host, r.status, detail))
        if self.assess:
            sink.log("  %sASSESSMENT — hosts were read, nothing was changed.%s" % (c["yel"], c["rst"]))
        elif not self.apply:
            sink.log("  %sDRY RUN — no host was contacted. Re-run with --apply to execute.%s" % (c["yel"], c["rst"]))

    def manifest(self, rc: int, started: str, finished: str) -> dict:
        """The run record. Task names, statuses and timings only — never task
        output, which may carry secrets."""
        return {
            "kind": "playbook_run",
            "run_id": "%s-run" % self.now,
            "playbook": self.doc.get("name"),
            "playbook_path": os.path.abspath(self.path),
            "status": ("success" if rc == 0 else "drift" if rc == EX_DRIFT and self.assess
                       else "incomplete" if rc == EX_CONTRACT else "failed"),
            "rc": rc,
            "dry_run": not self.apply,
            "mode": "apply" if self.apply else ("assess" if self.assess else "dry-run"),
            "started_at": started,
            "finished_at": finished,
            **({"change": self.change} if self.change else {}),
            **({"needs": list(self.doc["needs"])} if self.doc.get("needs") else {}),
            "hosts": [{"host": r.host, "status": r.status, **({"note": r.note} if r.note else {}),
                       "tasks": [dict({"name": t.name, "type": t.kind, "status": t.status, "rc": t.rc, "seconds": t.seconds},
                                      **({"controls": list(t.controls)} if t.controls else {}))
                                 for t in r.tasks]} for r in self.results],
        }
