"""Platforms: what ShiftMule can do on each kind of host, said plainly.

This is the framework for the Unix plan (``docs/unix-plan.md``). It answers one
question from a census postcard: *which tier is this host in?*

* ``supported`` — GNU/Linux with systemd. Debian family and RHEL family,
  including Oracle Linux. Every task type is tested there.
* ``limited`` — Oracle Solaris 11.4 and illumos (OmniOS). The verbs marked
  ``yes`` are run against a real machine of each kind on every change
  (``lab/sunos``); the rest are refused by name before anything runs.
* ``census-only`` — AIX 7.2 / 7.3. ShiftMule can read the box (the census is
  POSIX sh) and that is all it claims. Nothing has been run against a real AIX
  LPAR; the entry below is a **stub** that records the intended ladders. The
  AIX slice is written and waits behind :func:`aix_preview`, which is off.
* ``untested`` — anything else (Alpine, other Unix). The census still works.
  A playbook's ``needs:`` decides whether such a host can take it.

Nothing in this module changes what a playbook does. It only describes.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

SUPPORTED = "supported"
LIMITED = "limited"
CENSUS_ONLY = "census-only"
UNTESTED = "untested"

# Verb status words used in the capability table.
YES = "yes"
REFUSED = "refused"        # not offered on this platform; a task of this type is refused by name
PLANNED = "planned"        # in the Unix plan, not implemented
READ_ONLY = "read-only"   # planned, and only ever to read state until a real machine is tested
NO = "no"

# The AIX slice (file, line, copy by tar, SRC read-only) is written and tested
# against stand-in tools. It has never run on AIX, so it is off unless the
# operator sets this on the control node, for the one purpose of trying it on a
# real LPAR (lab/aix). It is a preview switch, not a feature flag to ship with.
AIX_PREVIEW_ENV = "SHIFTMULE_AIX_PREVIEW"


def aix_preview() -> bool:
    return os.environ.get(AIX_PREVIEW_ENV, "") == "1"


_AIX_LEVEL = re.compile(r"^(\d)(\d)00-(\d\d)")


@dataclass(frozen=True, slots=True)
class Platform:
    key: str
    label: str
    tier: str
    shell: str
    identity: str
    checksum: tuple[str, ...]      # the ladder, first usable wins
    copy: tuple[str, ...]
    service: str
    package: str
    verbs: tuple[tuple[str, str], ...]   # (verb, status) in the order an operator asks
    notes: tuple[str, ...] = ()

    def verb(self, name: str) -> str:
        return dict(self.verbs).get(name, NO)


LINUX_GNU = Platform(
    key="linux-gnu", label="Linux (GNU, systemd)", tier=SUPPORTED, shell="sh / bash",
    identity="/etc/os-release", checksum=("sha256sum",), copy=("rsync",), service="systemctl",
    package="apt, dnf, yum",
    verbs=(("census", YES), ("shell", YES), ("copy", YES), ("file / line", YES), ("service", YES),
           ("package", YES), ("user / group", YES)),
    notes=("Debian family and RHEL family, including Oracle Linux 8 and 9.",),
)

_SUNOS_VERBS = (("census", YES), ("shell", YES), ("copy", YES), ("file / line", YES), ("service", YES),
                ("package", YES), ("user / group", REFUSED))

SOLARIS = Platform(
    key="solaris", label="Solaris 11.4", tier=LIMITED, shell="bash, else ksh93 as /bin/sh",
    identity="/etc/os-release, else uname", checksum=("digest -a sha256", "sha256sum", "openssl dgst -sha256"),
    copy=("rsync", "tar over ssh"), service="svcs / svcadm (SMF)", package="IPS pkg",
    verbs=_SUNOS_VERBS,
    notes=("Run on Oracle Solaris 11.4.90 (CBE), x86_64: a global zone and a non-global zone.",
           "A systemd unit name is not an SMF FMRI. A service name must contain a colon.",
           "svcadm enable also starts a service; `enabled` and `state` must agree when both are given.",
           "pkg never creates a boot environment here: a package that needs one is refused by pkg.",
           "sysctl, mount, user and group are Linux only and are refused by name.",
           "become stays sudo -n until someone who uses pfexec asks.",
           "The zone name is reported. A global zone's networking is not managed."),
)

ILLUMOS = Platform(
    key="illumos", label="illumos (OmniOS)", tier=LIMITED, shell="bash, else ksh93 as /bin/sh",
    identity="/etc/os-release", checksum=("digest -a sha256", "sha256sum", "openssl dgst -sha256"),
    copy=("rsync", "tar over ssh"), service="svcs / svcadm (SMF)", package="IPS pkg",
    verbs=_SUNOS_VERBS,
    notes=("Run on OmniOS r151060, x86_64. Other illumos distributions share the tools but are not tested.",
           "Same rules as Solaris 11.4: FMRIs for services, IPS for packages, no boot environment."),
)

AIX = Platform(
    key="aix", label="AIX 7.2 / 7.3", tier=CENSUS_ONLY, shell="ksh",
    identity="oslevel -s, uname -L", checksum=("cksum -h SHA256 (7.2 TL2+)", "openssl dgst -sha256"),
    copy=("tar over ssh",), service="lssrc / startsrc (SRC)", package="installp (not the Toolbox)",
    verbs=(("census", YES), ("shell", PLANNED), ("copy", PLANNED), ("file / line", PLANNED),
           ("service", READ_ONLY), ("package", NO), ("user / group", NO)),
    notes=("Stub: never run against a real AIX LPAR.",
           "Every task except shell is refused there. SHIFTMULE_AIX_PREVIEW=1 turns on the unproven slice, for lab/aix.",
           "A systemd unit name is not an SRC subsystem name.",
           "user stays Linux-only: stock AIX wants mkuser and lsuser, not useradd.",
           "ShiftMule sits beside NIM as the runbook and the evidence, not instead of it."),
)

OTHER = Platform(
    key="other", label="Other (not tested)", tier=UNTESTED, shell="sh",
    identity="/etc/os-release, else uname", checksum=(), copy=(), service="-", package="-",
    verbs=(("census", YES), ("shell", NO), ("copy", NO), ("file / line", NO), ("service", NO),
           ("package", NO), ("user / group", NO)),
    notes=("The census works. Declare needs: in a playbook and the contract decides.",),
)

ALL = (LINUX_GNU, SOLARIS, ILLUMOS, AIX, OTHER)


def aix_level(os_version: str) -> tuple[int, int, int] | None:
    """``7200-05-03-2148`` -> (7, 2, 5): version, release, technology level."""
    match = _AIX_LEVEL.match(os_version or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def platform_for(facts: dict[str, str] | None) -> Platform:
    """The platform a postcard's facts describe. Unknown stays OTHER."""
    facts = facts or {}
    os_id = facts.get("os_id", "").lower()
    if facts.get("kernel") == "SunOS" or os_id == "solaris":
        # One kernel name, two families. Oracle Solaris says ID=solaris (or has
        # no os-release at all); every illumos distribution names itself.
        return SOLARIS if os_id in ("solaris", "unknown", "") else ILLUMOS
    if os_id == "aix" or facts.get("kernel") == "AIX":
        return AIX
    # "Supported" is a statement about tools, not about a distribution's name.
    if facts.get("kernel") == "Linux" and facts.get("init") == "systemd" and facts.get("checksum_tool") == "sha256sum":
        return LINUX_GNU
    return OTHER


def is_sunos(facts: dict[str, str] | None) -> bool:
    """Solaris or illumos: the hosts that get SMF, IPS and the tar copy."""
    return platform_for(facts) in (SOLARIS, ILLUMOS)


def in_plan(facts: dict[str, str] | None) -> tuple[bool, str]:
    """Is this host a release that has been tested, or that the Unix plan
    covers? ``(yes, why-not)``.

    Solaris 11.4, OmniOS, and AIX 7.2 / 7.3. A SunOS host outside that still
    gets the SunOS tools; the note says nobody has watched it work.
    """
    facts = facts or {}
    platform = platform_for(facts)
    version = facts.get("os_version", "")
    if platform is SOLARIS:
        if version.startswith("11.4"):
            return True, ""
        return False, "Solaris %s is not tested (11.4 only)" % (version or "of unknown release")
    if platform is ILLUMOS:
        if facts.get("os_id", "").lower() == "omnios":
            return True, ""
        return False, "%s is illumos but not tested (OmniOS only)" % (facts.get("os_id") or "this distribution")
    if platform is AIX:
        level = aix_level(version)
        if level and level[:2] in ((7, 2), (7, 3)):
            return True, ""
        return False, "AIX %s is outside the plan (7.2 and 7.3 only)" % (version or "of unknown level")
    return True, ""
