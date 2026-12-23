"""Ladders: pick the tool a host actually has, from its census postcard.

The Unix plan (``docs/unix-plan.md``) put the checksum and copy ladders behind
the census first and wired them in only after real machines had answered:

* ``copy_method`` and ``SUM_FUNCTION`` drive the ``sync`` task's tar copy
  (:mod:`shiftmule.playbook.tarcopy`) on **Solaris 11.4 and illumos only**;
* ``service_name_problem`` is the service-name rule the pre-flight check
  applies (:mod:`shiftmule.yard.preflight`);
* everything about **AIX** is still run against stub tools and nothing else.
  An AIX host gets the tar copy only under the preview switch
  (:func:`shiftmule.yard.platforms.aix_preview`), which is off.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from .platforms import AIX, YES, aix_level, aix_preview, platform_for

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
    ``cksum -h SHA256`` (AIX 7.2 TL2 and later only), ``openssl``. On a SunOS
    kernel ``digest`` comes first: it is in the core system there, and
    ``sha256sum`` is an optional GNU package.
    """
    q = shlex.quote(path)
    if facts.get("kernel") == "SunOS" and _has(facts, "digest"):
        return Rung("digest", "digest -a sha256 %s" % q, "Solaris digest")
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


def sync_method(facts: dict[str, str] | None) -> str:
    """What the ``sync`` task uses on this host: ``rsync`` or ``tar``.

    ``tar`` only where the census says the host has no rsync **and** the tar
    copy has been run on a real machine of that kind (``copy`` is ``yes`` in
    the platform table: Solaris 11.4, illumos). No postcard, a host with rsync,
    AIX, Alpine: ``rsync``, exactly as before. AIX takes the tar road only
    under the preview switch.
    """
    facts = facts or {}
    platform = platform_for(facts)
    proven = platform.verb("copy") == YES or (platform is AIX and aix_preview())
    if facts.get("has_rsync") == "no" and _has(facts, "tar") and proven:
        return "tar"
    return "rsync"


# A shell function `sm_sum FILE` that prints the file's SHA-256 and nothing
# else, by the same ladder the census reports as checksum_tool. POSIX sh. It
# reads the file on stdin where the tool allows, so a name is never an option.
#
# The AIX rung is asked by trying it, not by reading the technology level:
# `cksum -h SHA256` exists from 7.2 TL2, and a host either takes the flag or
# does not. Its output is read for the first 64 hex digits, whatever surrounds
# them. Written from IBM's documentation; never run on AIX.
SUM_FUNCTION = r"""
sm_hex() { sed -n 's/.*\([0-9a-fA-F]\{64\}\).*/\1/p' | sed -n 1p | tr 'A-F' 'a-f'; }
if [ "$(uname -s 2>/dev/null)" = SunOS ] && command -v digest >/dev/null 2>&1; then SM_SUM=digest; sm_sum() { digest -a sha256 < "$1"; }
elif [ "$(uname -s 2>/dev/null)" = AIX ] && cksum -h SHA256 < /dev/null >/dev/null 2>&1; then SM_SUM=cksum; sm_sum() { cksum -h SHA256 < "$1" | sm_hex; }
elif command -v sha256sum >/dev/null 2>&1; then SM_SUM=sha256sum; sm_sum() { sha256sum < "$1" | cut -c1-64; }
elif command -v sha256 >/dev/null 2>&1; then SM_SUM=sha256; sm_sum() { sha256 -q < "$1"; }
elif command -v digest >/dev/null 2>&1; then SM_SUM=digest; sm_sum() { digest -a sha256 < "$1"; }
elif command -v openssl >/dev/null 2>&1; then SM_SUM=openssl; sm_sum() { openssl dgst -sha256 < "$1" | sm_hex; }
else echo "no SHA-256 tool on this host (looked for sha256sum, sha256, digest, openssl)" >&2; exit 4; fi
"""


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
    systemd unit, and on a systemd host a name must not be an FMRI. Lint has
    no census, so the pre-flight check applies this once a postcard exists.
    """
    tool = facts.get("service_tool", "")
    if tool == "systemctl" and ("/" in name or name.startswith("svc:")):
        return "%r is an SMF FMRI; on this host services are systemd units, such as sshd.service" % name
    if tool == "svcs" and ":" not in name:
        return ("%r is not an SMF service: on this host a name must be an FMRI with a colon, "
                "such as network/ssh:default" % name)
    if tool == "lssrc" and (name.endswith((".service", ".socket", ".timer", ".target")) or "@" in name
                            or "/" in name or ":" in name):
        return "%r looks like a systemd unit; on this host services are SRC subsystems (see lssrc -a)" % name
    return None
