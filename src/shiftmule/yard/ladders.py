"""Ladders: pick the tool a host actually has, from its census postcard.

Step 3 of the Unix plan (``docs/unix-plan.md``): *put the checksum and copy
ladders behind census, test them with stubs*. This module is exactly that and
no more:

* it **selects** — which checksum tool, which copy method, from census facts;
* it **builds** the command lines;
* it is **not wired into any task**. ``sync`` still uses rsync and the
  resources still call ``sha256sum``. Yard's contract refuses a host that lacks
  them. Wiring these in waits for a real Solaris VM and a real AIX LPAR.

Every command here has been run against stub tools only.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from .platforms import AIX, aix_level, platform_for

_HEX64 = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])")
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_./:@%+,=\-]+$")


class LadderError(Exception):
    """No rung of the ladder is usable on this host."""


@dataclass(frozen=True, slots=True)
class Rung:
    tool: str            # what the census calls it
    command: str         # remote shell command, path already quoted
    why: str             # one line an operator can read


def _has(facts: dict[str, str], tool: str) -> bool:
    return facts.get("has_" + tool) == "yes"


def checksum(facts: dict[str, str], path: str) -> Rung:
    """The command that prints a SHA-256 for ``path`` on this host.

    Order: ``sha256sum`` (GNU), ``sha256`` (BSD), ``digest`` (Solaris),
    ``cksum -h SHA256`` (AIX 7.2 TL2 and later only), ``openssl``.
    """
    q = shlex.quote(path)
    if _has(facts, "sha256sum"):
        return Rung("sha256sum", "sha256sum -- %s" % q, "GNU coreutils")
    if _has(facts, "sha256"):
        return Rung("sha256", "sha256 -q %s" % q, "BSD sha256")
    if _has(facts, "digest"):
        return Rung("digest", "digest -a sha256 %s" % q, "Solaris digest")
    if _has(facts, "cksum") and platform_for(facts) is AIX:
        level = aix_level(facts.get("os_version", ""))
        # cksum grew -h SHA256 in AIX 7.2 TL2. An older box falls through.
        if level and (level[:2] > (7, 2) or (level[:2] == (7, 2) and level[2] >= 2)):
            return Rung("cksum", "cksum -h SHA256 %s" % q, "AIX cksum (7.2 TL2 or later)")
    if _has(facts, "openssl"):
        return Rung("openssl", "openssl dgst -sha256 %s" % q, "OpenSSL")
    raise LadderError("no SHA-256 tool found (looked for sha256sum, sha256, digest, cksum -h on AIX, openssl)")


def parse_checksum(stdout: str) -> str | None:
    """The 64-hex digest in a tool's output, whatever shape the line has:
    ``<hex>  file``, ``<hex>``, ``SHA256(file)= <hex>``."""
    match = _HEX64.search(stdout)
    return match.group(1).lower() if match else None


def copy_method(facts: dict[str, str]) -> str:
    """``rsync`` when the host has it, else ``tar`` (tar piped over ssh).
    The AIX Toolbox and the Solaris package that ships rsync are not required."""
    if _has(facts, "rsync"):
        return "rsync"
    if _has(facts, "tar"):
        return "tar"
    raise LadderError("neither rsync nor tar found on the host")


def tar_copy(src_dir: str, dest_dir: str) -> tuple[list[str], str]:
    """A directory copy without rsync: ``(local argv, remote command)``.

    The caller pipes the first into ssh running the second. Plain ``tar cf -`` /
    ``tar xf -`` and nothing else: no GNU-only flags, so Solaris and AIX tar
    both take it. It does **not** delete, and it does not report what changed —
    it is a copy, not a sync. Not wired into the ``sync`` task.
    """
    for label, value in (("src", src_dir), ("dest", dest_dir)):
        if not _SAFE_PATH.match(value) or value.startswith("-"):
            raise LadderError("%s path %r has characters this stub does not handle" % (label, value))
    local = ["tar", "cf", "-", "-C", src_dir, "."]
    remote = "mkdir -p %s && cd %s && tar xf -" % (shlex.quote(dest_dir), shlex.quote(dest_dir))
    return local, remote


def service_name_problem(facts: dict[str, str], name: str) -> str | None:
    """Why ``name`` cannot be a service on this host, or None.

    A systemd unit name is not an SMF FMRI and not an SRC subsystem name, and
    ShiftMule will not pretend otherwise. On an SMF host a name must contain a
    colon (``network/ssh:default``). On an SRC host a name must not look like a
    systemd unit. Not wired into lint: lint has no census. A stub for the
    service-name rule the Unix plan asks for.
    """
    tool = facts.get("service_tool", "")
    if tool == "svcs" and ":" not in name:
        return ("%r is not an SMF service: on this host a name must be an FMRI with a colon, "
                "such as network/ssh:default" % name)
    if tool == "lssrc" and (name.endswith((".service", ".socket", ".timer", ".target")) or "@" in name):
        return "%r looks like a systemd unit; on this host services are SRC subsystems (see lssrc -a)" % name
    return None
