"""Pre-flight: what a host's census says it cannot take from this playbook.

Lint reads a playbook without knowing any host. The contract (``needs:``)
knows which commands a host has. This is the third reader: it knows what
*kind* of host each one is, from its census postcard, and names the tasks that
have no form there — before a run opens a socket to it.

It only speaks when it is sure. A host with no postcard, a templated name it
cannot read yet, a task behind a ``when:`` (the run decides whether it applies
to this host), a Linux host: nothing is said and nothing changes. What it
refuses is refused again by the task itself on the host, so a stale or missing
postcard costs a clear failure, never a wrong change.
"""

from __future__ import annotations

from .ladders import service_name_problem, sync_method
from .platforms import AIX, LIMITED, REFUSED, aix_preview, platform_for

# Resource task types that exist on Linux only, and the verb column each belongs to.
_LINUX_ONLY = ("sysctl", "mount", "user", "group")
# Every task type that describes a state. On AIX none of them runs: census only.
_RESOURCES = ("file", "line", "sysctl", "service", "package", "user", "group", "mount")


def _templated(value) -> bool:
    return isinstance(value, str) and "{{" in value


def playbook_problems(doc: dict, facts: dict[str, str] | None) -> list[str]:
    """Reasons this host cannot take this playbook, in task order. Empty: none known."""
    if not facts:
        return []
    platform = platform_for(facts)
    limited = platform.tier == LIMITED
    problems: list[str] = []
    for i, task in enumerate(doc.get("tasks") or []):
        if not isinstance(task, dict):
            continue
        # A guarded task may never run on this host: that is what the guard is
        # for in a playbook that serves two kinds of host. Leave it to the run,
        # where the task itself still refuses what it cannot do.
        if task.get("when") is not None:
            continue
        label = task.get("name") or "task %d" % (i + 1)
        if platform is AIX:
            problems.extend(_aix(task, label, facts))
            continue
        if limited:
            for kind in _LINUX_ONLY:
                if kind in task:
                    problems.append("%s: %s is Linux only and has no form on %s" % (label, kind, platform.label))
        service = task.get("service")
        # The name rule is applied where it has been watched working: systemd
        # and SMF. AIX (SRC) keeps its rule in ladders, unwired, until an LPAR.
        if (isinstance(service, dict) and service.get("name") and not _templated(service["name"])
                and facts.get("service_tool") in ("systemctl", "svcs")):
            why = service_name_problem(facts, str(service["name"]))
            if why:
                problems.append("%s: %s" % (label, why))
            elif facts.get("service_tool") == "svcs" and (
                    (service.get("enabled") is True and service.get("state") == "stopped")
                    or (service.get("enabled") is False and service.get("state") == "started")):
                problems.append("%s: on SMF enabling a service starts it, so enabled and state must agree" % label)
        package = task.get("package")
        if isinstance(package, dict) and facts.get("pkg") not in ("pkg", "none", None, ""):
            names = package.get("name")
            for name in ([names] if isinstance(names, str) else names if isinstance(names, list) else []):
                if isinstance(name, str) and "/" in name and not _templated(name):
                    problems.append("%s: %r is an IPS package name; this host installs with %s" % (label, name, facts["pkg"]))
        sync = task.get("sync")
        if isinstance(sync, dict) and sync.get("delete") is True and sync_method(facts) == "tar":
            problems.append("%s: delete: true needs rsync on the host; the tar copy never removes a file" % label)
    return problems


def _aix(task: dict, label: str, facts: dict[str, str]) -> list[str]:
    """AIX is census only: every resource task is named and the host skipped.
    Under the preview switch the slice that is written is let through, and
    what has no AIX form at all is still named."""
    kinds = [k for k in _RESOURCES if k in task]
    if not aix_preview():
        out = ["%s: AIX is census only in this release; %s is not run there" % (label, k) for k in kinds]
        # A copy would go by rsync, as on any host with no proven tar road. Say
        # so now if the census already knows this host has none.
        out += ["%s: %s needs rsync on the host, and this one has none; AIX has no copy by tar in this release"
                % (label, k) for k in ("sync", "fetch") if isinstance(task.get(k), dict) and facts.get("has_rsync") == "no"
                and not str(task[k].get("src", "")).startswith(("stdout:", "stderr:"))]
        return out
    out = ["%s: %s has no form on AIX" % (label, k) for k in kinds if k in _LINUX_ONLY + ("package",)]
    service = task.get("service")
    if isinstance(service, dict) and service.get("name") and not _templated(service["name"]):
        why = service_name_problem(facts, str(service["name"]))
        if why:
            out.append("%s: %s" % (label, why))
        elif "enabled" in service:
            out.append("%s: SRC has no enabled-at-boot switch, so 'enabled' has no form on AIX; give 'state' alone" % label)
    sync = task.get("sync")
    if isinstance(sync, dict) and sync.get("delete") is True and sync_method(facts) == "tar":
        out.append("%s: delete: true needs rsync on the host; the tar copy never removes a file" % label)
    return out


def verbs_refused(facts: dict[str, str] | None) -> list[str]:
    """The verb columns this host's platform refuses, for the platform table."""
    return [verb for verb, status in platform_for(facts).verbs if status == REFUSED]
