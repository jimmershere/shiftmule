"""Resources: task types that describe a state instead of a command.

A resource task says what should be true on a host (``file`` has this owner and
mode, ``sysctl`` has this value) and ShiftMule works out whether anything needs
doing. Every resource is two small shell scripts:

* a **probe**, which only reads, and ends with one line: ``SM_STATE=ok`` or
  ``SM_STATE=drift: <why>``;
* an **enforce** script, run only when the probe reported drift, after which
  the probe runs again to prove the change took.

That gives three ways to run the same task: dry run (contact nothing, print
both scripts' purpose), ``--assess`` (probe only: compliant or drifted, nothing
changed) and ``--apply`` (probe, enforce if needed, probe again).

Targets still need only ``sshd`` and a shell with the usual base utilities;
nothing is installed. Values reach the scripts as shell-quoted assignments, so a
path or a config line is never interpreted by the shell.

One script serves every platform and asks the host what it is (``uname -s``),
the same way ``package`` has always asked which package manager is there. On
Linux each script takes the path it always took. On Solaris and illumos
(``SunOS``) ``file`` and ``line`` use POSIX tools only, ``service`` speaks SMF
and ``package`` speaks IPS; ``sysctl``, ``mount``, ``user`` and ``group`` say
they are Linux only and stop before changing anything. The scripts are POSIX
``sh``: they run under bash, dash and ksh93 alike.

On **AIX** every script stops at its first lines: AIX is census only. The AIX
slice exists (POSIX ``file`` and ``line``; ``service`` reads SRC subsystems and
never changes one) and is reached only when the control node sets the preview
switch, which the scripts receive as ``SM_AIX_PREVIEW``. It has never run on AIX.

Drift reasons are written to the terminal only. They never contain file
content, because a config line may be a secret.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from shiftmule.yard.platforms import aix_preview

RESOURCE_TYPES = ("file", "line", "sysctl", "service", "package", "user", "group", "mount")

CONTROL_RE = re.compile(r"^[A-Z][A-Z0-9_]*:[A-Za-z0-9][A-Za-z0-9().\-]*$")
MODE_RE = re.compile(r"^[0-7]{3,4}$")
SYSCTL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-/]*$")
UNIT_RE = re.compile(r"^[A-Za-z0-9@_.:,/\-]+$")   # a systemd unit, or an SMF FMRI (network/ssh:default)
ACCOUNT_RE = re.compile(r"^[a-z_][a-z0-9_\-]*\$?$")
PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._:/\-]*$")   # apt/rpm name, or an IPS name (network/rsync)
MOUNT_OPT_RE = re.compile(r"^[a-z0-9_]+(=[A-Za-z0-9_.:\-]+)?$")
SSH_UNITS = {"ssh", "sshd", "ssh.service", "sshd.service", "ssh.socket", "sshd.socket"}
SSH_FMRI_RE = re.compile(r"(^|/)network/ssh(:|$)")   # svc:/network/ssh:default and its short forms
DEFAULT_SYSCTL_FILE = "/etc/sysctl.d/90-shiftmule.conf"


@dataclass(slots=True)
class Plan:
    """What one resource task means on one host."""

    want: str                      # one line: the desired state, for humans
    probe: str                     # read-only script; prints SM_STATE=...
    enforce: str                   # script that makes it so
    probe_become: bool | None = None    # None: follow the task's `become`
    enforce_become: bool | None = None
    refuse: str = ""               # non-empty: never run this on this host


def _assign(**values) -> str:
    """``NAME='value'`` lines, shell-quoted. None becomes the empty string."""
    return "".join("%s=%s\n" % (k, shlex.quote("" if v is None else str(v))) for k, v in values.items())


# Every script starts by asking the host what it is. On SunOS the tools a
# resource needs live in /usr/sbin, which a login over ssh does not always have
# on PATH, and the awk that reads ENVIRON is the XPG4 one.
_OS = r"""
SM_OS=$(uname -s 2>/dev/null)
SM_AWK=awk
case "$SM_OS" in
  SunOS)
    PATH=/usr/sbin:/usr/bin:/sbin:$PATH; export PATH
    [ ! -x /usr/xpg4/bin/awk ] || SM_AWK=/usr/xpg4/bin/awk ;;
  AIX)
    PATH=$PATH:/usr/sbin:/usr/bin; export PATH ;;
esac
"""

# The first lines of every resource script, probe and enforce alike. An AIX
# host goes no further unless the control node set the preview switch.
_AIX_GATE = r"""
case "$(uname -s 2>/dev/null)" in AIX)
  [ "${SM_AIX_PREVIEW:-0}" = 1 ] || { echo "AIX is census only in this release: no task but shell is run there, because none has been proved on a real AIX system (docs/unix-plan.md)" >&2; exit 4; } ;;
esac
"""


def _linux_only(kind: str) -> str:
    """A guard for a resource with no Solaris, illumos or AIX form. Exit 4 is
    a probe that could not read: the task fails before anything is changed."""
    return _OS + ('case "$SM_OS" in SunOS|AIX) echo "%s is Linux only: it has no form on $SM_OS in this release '
                  '(see docs/unix-plan.md)" >&2; exit 4 ;; esac\n' % kind)


def _keys(problems: list[str], where: str, body, allowed: tuple, required: tuple = ()) -> bool:
    if not isinstance(body, dict):
        problems.append("%s must be a mapping" % where)
        return False
    for key in body:
        if key not in allowed:
            problems.append("%s: unknown key %r (allowed: %s)" % (where, key, ", ".join(allowed)))
    for key in required:
        if body.get(key) in (None, "", []):
            problems.append("%s: %r is required" % (where, key))
    return True


def _templated(value) -> bool:
    return isinstance(value, str) and "{{" in value


def _choice(problems, where, body, key, allowed) -> None:
    value = body.get(key)
    if value is not None and not _templated(value) and value not in allowed:
        problems.append("%s: %s must be one of: %s" % (where, key, ", ".join(allowed)))


def _match(problems, where, body, key, pattern, what) -> None:
    value = body.get(key)
    if value is None or _templated(value):
        return
    if not isinstance(value, str) or not pattern.match(value):
        problems.append("%s: %s %r is not %s" % (where, key, value, what))


def _names(body) -> list[str]:
    names = body["name"]
    return [names] if isinstance(names, str) else [str(n) for n in names]


def lint_controls(problems: list[str], where: str, value) -> None:
    if not isinstance(value, list) or not value:
        problems.append("%s: controls must be a non-empty list, e.g. [\"NIST_SP_800_53:CM-6\"]" % where)
        return
    for item in value:
        if not isinstance(item, str) or not CONTROL_RE.match(item):
            problems.append("%s: control %r must look like FRAMEWORK:ID (NIST_SP_800_53:CM-6, CMS_ARS:CM-6, CIS:5.2.4)"
                            % (where, item))


# ---------------------------------------------------------------------------
# file
# ---------------------------------------------------------------------------
# What a file is, who owns it and its mode. GNU stat on Linux, as always. Off
# Linux there is no `stat -c` to rely on (on Solaris it comes with an optional
# package), so the same four answers are read from `ls -ld`, which POSIX fixes:
# ten mode characters, links, owner, group. The mode is turned back into octal.
_STAT = r"""
if [ "$SM_OS" = Linux ]; then
  sm_type() { stat -c %F -- "$1"; }
  sm_owner() { stat -c %U -- "$1"; }
  sm_group() { stat -c %G -- "$1"; }
  sm_mode() { stat -c %a -- "$1"; }
else
  sm_type() {
    if [ -L "$1" ]; then echo "symbolic link"
    elif [ -d "$1" ]; then echo directory
    elif [ -f "$1" ]; then echo "regular file"
    elif [ -e "$1" ]; then echo "special file"
    else return 1; fi
  }
  sm_ls() { LC_ALL=C ls -ld -- "$1"; }
  sm_owner() { sm_ls "$1" | "$SM_AWK" '{print $3; exit}'; }
  sm_group() { sm_ls "$1" | "$SM_AWK" '{print $4; exit}'; }
  sm_mode() {
    sm_ls "$1" | "$SM_AWK" '{
      s = substr($1, 2, 9); m = 0; x = 0
      for (i = 1; i <= 9; i++) {
        c = substr(s, i, 1); bit = 2 ^ (9 - i); special = (i == 3) ? 4 : (i == 6) ? 2 : 1
        if (c == "r" || c == "w" || c == "x") m += bit
        else if (c == "s" || c == "t") { m += bit; x += special }
        else if (c == "S" || c == "T" || c == "l" || c == "L") x += special
      }
      printf "%o\n", x * 512 + m; exit
    }'
  }
fi
"""

_FILE_PROBE = _OS + _STAT + r"""
if [ ! -e "$P" ] && [ ! -L "$P" ]; then
  if [ "$S" = absent ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $P does not exist"; fi
  exit 0
fi
if [ "$S" = absent ]; then echo "SM_STATE=drift: $P exists"; exit 0; fi
T=$(sm_type "$P") || exit 4
d=""
case "$S" in
  file) case "$T" in regular*) ;; *) d="$d is a $T, not a file;" ;; esac ;;
  directory) [ "$T" = directory ] || d="$d is a $T, not a directory;" ;;
esac
if [ -n "$O" ]; then U=$(sm_owner "$P"); [ "$U" = "$O" ] || d="$d owner is $U, want $O;"; fi
if [ -n "$G" ]; then U=$(sm_group "$P"); [ "$U" = "$G" ] || d="$d group is $U, want $G;"; fi
if [ -n "$M" ]; then U=$(sm_mode "$P"); [ "$U" = "$M" ] || d="$d mode is $U, want $M;"; fi
if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift:$d"; fi
"""

_FILE_ENFORCE = r"""
set -e
case "$S" in
  absent)
    if [ -d "$P" ] && [ ! -L "$P" ]; then rmdir -- "$P"; else rm -f -- "$P"; fi
    exit 0 ;;
  directory) mkdir -p -- "$P" ;;
  file) [ -e "$P" ] || (umask 077; : > "$P") ;;
  *) [ -e "$P" ] || { echo "$P does not exist; set state: file or state: directory to create it" >&2; exit 1; } ;;
esac
[ -z "$O" ] || chown -- "$O" "$P"
[ -z "$G" ] || chgrp -- "$G" "$P"
[ -z "$M" ] || chmod -- "$M" "$P"
"""


def _lint_file(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("path", "state", "owner", "group", "mode"), ("path",)):
        return
    _choice(problems, where, body, "state", ("file", "directory", "absent"))
    mode = body.get("mode")
    if mode is not None and not _templated(mode):
        if not isinstance(mode, str):
            problems.append("%s: mode must be a quoted string such as \"0600\" "
                            "(unquoted, YAML reads 0600 as the number 384)" % where)
        elif not MODE_RE.match(mode):
            problems.append("%s: mode %r is not an octal mode such as \"0644\"" % (where, mode))
    if body.get("state") == "absent":
        notes.append("%s: state: absent removes the file (or the directory, only if it is empty)" % where)


def _plan_file(body, host) -> Plan:
    mode = body.get("mode")
    mode = (str(mode).lstrip("0") or "0") if mode is not None else ""
    env = _assign(P=body["path"], S=body.get("state"), O=body.get("owner"), G=body.get("group"), M=mode)
    bits = [b for b in (body.get("state"), body.get("owner") and "owner " + str(body["owner"]),
                        body.get("group") and "group " + str(body["group"]),
                        body.get("mode") and "mode " + str(body["mode"])) if b]
    return Plan("%s: %s" % (body["path"], ", ".join(bits) or "exists"), env + _FILE_PROBE, env + _FILE_ENFORCE)


# ---------------------------------------------------------------------------
# line
# ---------------------------------------------------------------------------
_LINE_COUNT = _OS + r"""
count() {
  L="$L" R="$R" "$SM_AWK" 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l{h++;next} r!=""&&$0~r{o++} END{printf "%d %d\n",h,o}' "$P"
}
"""

_LINE_PROBE = _LINE_COUNT + r"""
if [ ! -f "$P" ]; then
  if [ "$S" = absent ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $P does not exist"; fi
  exit 0
fi
[ -r "$P" ] || { echo "cannot read $P (use become: true)" >&2; exit 4; }
set -- $(count)
if [ "$S" = absent ]; then
  if [ "$1" = 0 ] && [ "$2" = 0 ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $(($1+$2)) matching line(s) present in $P"; fi
elif [ "$1" = 0 ]; then
  echo "SM_STATE=drift: the line is not in $P ($2 other line(s) match the pattern)"
elif [ "$2" != 0 ]; then
  echo "SM_STATE=drift: $2 other line(s) in $P match the pattern"
else
  echo SM_STATE=ok
fi
"""

# The candidate file is written beside the real one and moved over it, so a
# reader never sees half a file. Linux copies mode and owner with GNU
# --reference. Elsewhere `cp -p` onto the temporary file does the same job with
# POSIX tools, and a symbolic link is refused rather than replaced by a file.
_LINE_ENFORCE = _OS + r"""
set -e
if [ ! -f "$P" ]; then
  [ "$S" = absent ] && exit 0
  [ "$C" = 1 ] || { echo "$P does not exist; set create: true to create it" >&2; exit 1; }
  : > "$P"
fi
if [ "$SM_OS" = Linux ]; then
  P=$(readlink -f -- "$P")
elif [ -L "$P" ]; then
  echo "$P is a symbolic link; name the file it points to" >&2; exit 1
fi
T=$(mktemp "$P.shiftmule.XXXXXX")
trap 'rm -f "$T"' EXIT
[ "$SM_OS" = Linux ] || cp -p "$P" "$T"
if [ "$S" = absent ]; then
  L="$L" R="$R" "$SM_AWK" 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l||(r!=""&&$0~r){next} {print}' "$P" > "$T"
else
  L="$L" R="$R" "$SM_AWK" 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l||(r!=""&&$0~r){if(!done){print l;done=1};next} {print} END{if(!done)print l}' "$P" > "$T"
fi
if [ "$SM_OS" = Linux ]; then
  chmod --reference="$P" "$T"
  chown --reference="$P" "$T" 2>/dev/null || true
fi
__VALIDATE__
mv -f -- "$T" "$P"
trap - EXIT
if command -v restorecon >/dev/null 2>&1; then restorecon "$P" 2>/dev/null || true; fi
"""


def _lint_line(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("path", "line", "regexp", "state", "create", "validate"), ("path",)):
        return
    _choice(problems, where, body, "state", ("present", "absent"))
    state = body.get("state", "present")
    if state == "present" and not body.get("line"):
        problems.append("%s: 'line' is required unless state is absent" % where)
    if state == "absent" and not body.get("line") and not body.get("regexp"):
        problems.append("%s: state: absent needs 'line' or 'regexp'" % where)
    line = body.get("line")
    if isinstance(line, str) and "\n" in line:
        problems.append("%s: 'line' must be a single line" % where)
    regexp = body.get("regexp")
    if isinstance(regexp, str) and not _templated(regexp):
        if re.search(r"\\[sSdDwWbB]", regexp):
            problems.append("%s: regexp is a POSIX extended expression run by awk on the host; "
                            "write [[:space:]] or [0-9], not \\s or \\d" % where)
    if "create" in body and not isinstance(body["create"], bool):
        problems.append("%s: create must be true or false" % where)
    validate = body.get("validate")
    if validate is not None and (not isinstance(validate, str) or "%s" not in validate):
        problems.append("%s: validate must be a command containing %%s, which becomes the candidate file "
                        "(e.g. \"sshd -t -f %%s\")" % where)


def _plan_line(body, host) -> Plan:
    state = body.get("state", "present")
    env = _assign(P=body["path"], L=body.get("line"), R=body.get("regexp"), S=state,
                  C="1" if body.get("create") else "0")
    validate = body.get("validate")
    check = ""
    if validate:
        check = "%s || { echo \"validate failed; %s left unchanged\" >&2; exit 1; }" % (
            str(validate).replace("%s", '"$T"'), "$P")
    shown = body.get("line") if body.get("line") else "/%s/" % body.get("regexp")
    want = "%s: %s %r" % (body["path"], "no line" if state == "absent" else "has line", shown)
    return Plan(want, env + _LINE_PROBE, env + _LINE_ENFORCE.replace("__VALIDATE__", check))


# ---------------------------------------------------------------------------
# sysctl
# ---------------------------------------------------------------------------
_SYSCTL_PROBE = _linux_only("sysctl") + r"""
command -v sysctl >/dev/null 2>&1 || { echo "sysctl is not installed on this host" >&2; exit 4; }
norm() { tr -s '[:space:]' ' ' | sed 's/^ //; s/ $//'; }
cur=$(sysctl -n -- "$N" 2>/dev/null | norm) || true
d=""
[ "$cur" = "$V" ] || d="$d live value is '${cur:-unset}', want '$V';"
saved=""
if [ -r "$F" ]; then
  saved=$(N="$N" awk -F= 'BEGIN{n=ENVIRON["N"]} /^[[:space:]]*[#;]/{next} {k=$1; gsub(/[[:space:]]/,"",k); if(k==n){v=$0; sub(/^[^=]*=/,"",v); last=v; found=1}} END{if(found)print last}' "$F" | norm)
fi
[ "$saved" = "$V" ] || d="$d not persisted in $F;"
if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift:$d"; fi
"""

_SYSCTL_ENFORCE = r"""
set -e
mkdir -p -- "$(dirname -- "$F")"
[ -f "$F" ] || { : > "$F"; chmod 0644 "$F"; }
T=$(mktemp "$F.shiftmule.XXXXXX")
trap 'rm -f "$T"' EXIT
N="$N" awk -F= 'BEGIN{n=ENVIRON["N"]} {k=$1; gsub(/[[:space:]]/,"",k); if(k==n && $0 !~ /^[[:space:]]*[#;]/) next; print}' "$F" > "$T"
printf '%s = %s\n' "$N" "$V" >> "$T"
chmod 0644 "$T"
mv -f -- "$T" "$F"
trap - EXIT
sysctl -w "$N=$V" >/dev/null
"""


def _lint_sysctl(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "value", "file"), ("name",)):
        return
    if "value" not in body or body["value"] in (None, ""):
        problems.append("%s: 'value' is required" % where)
    if isinstance(body.get("value"), bool):
        problems.append("%s: value must be a number or a string, not true/false (write 1 or 0)" % where)
    _match(problems, where, body, "name", SYSCTL_RE, "a sysctl key such as net.ipv4.ip_forward")
    file_ = body.get("file")
    if file_ is not None and not _templated(file_) and not (isinstance(file_, str) and file_.startswith("/")):
        problems.append("%s: file must be an absolute path" % where)


def _plan_sysctl(body, host) -> Plan:
    value = " ".join(str(body["value"]).split())
    env = _assign(N=body["name"], V=value, F=body.get("file") or DEFAULT_SYSCTL_FILE)
    return Plan("%s = %s" % (body["name"], value), env + _SYSCTL_PROBE, env + _SYSCTL_ENFORCE)


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------
# SMF is not systemd with different spelling, and the script does not pretend
# it is. A name must be an FMRI that matches exactly one instance. `svcadm
# enable` both enables at boot and starts, so `enabled` alone means exactly
# that; `state` alone is a temporary change (-t) that lasts until the next
# boot; and the two together must agree. A service in maintenance is reported
# and left alone: clearing it is an operator's decision.
_SERVICE_SMF = r"""
# SRC on AIX, read only. A subsystem is active or inoperative; ShiftMule says
# which and never runs startsrc or stopsrc. SRC has no enabled-at-boot switch
# of its own (that is /etc/inittab or an rc file), so `enabled` has no form.
sm_src() {
  case "$N" in -*|*.service|*.socket|*.timer|*.target|*@*|*/*|*:*)
    echo "'$N' is not an SRC subsystem name: on this host services are SRC subsystems (list them with: lssrc -a)" >&2; exit 4 ;;
  esac
  [ -z "$E" ] || { echo "$N: SRC has no enabled-at-boot switch (that is /etc/inittab or an rc file), so 'enabled' has no form on AIX; give 'state' alone" >&2; exit 4; }
  out=$(LC_ALL=C lssrc -s "$N" 2>/dev/null) || { echo "no SRC subsystem named '$N' on this host (list them with: lssrc -a)" >&2; exit 4; }
  st=$(printf '%s\n' "$out" | "$SM_AWK" 'NR == 2 {print $NF}')
  [ -n "$st" ] || { echo "could not read the status of '$N' from lssrc" >&2; exit 4; }
}

sm_smf() {
  case "$N" in -*) echo "'$N' is not an SMF service name" >&2; exit 4 ;; esac
  case "$N" in *:*) ;; *) echo "'$N' is not an SMF service: on this host a name must be an FMRI with a colon, such as network/ssh:default" >&2; exit 4 ;; esac
  case "$E:$S" in true:stopped|false:started)
    echo "$N: on SMF enabling a service starts it and disabling stops it, so enabled: $E with state: $S cannot both hold; give one, or make them agree" >&2; exit 4 ;;
  esac
  st=$(svcs -H -o state "$N" 2>/dev/null) || { echo "no SMF service instance matches '$N' on this host (list them with: svcs -a)" >&2; exit 4; }
  [ "$(printf '%s\n' "$st" | wc -l)" -eq 1 ] || { echo "'$N' matches more than one SMF instance; name one (svcs '$N')" >&2; exit 4; }
  # -c reads the current value. Without it illumos answers from the running
  # snapshot, which still says "true" after a persistent disable.
  en=$(svcprop -c -p general/enabled "$N" 2>/dev/null) || true
}
"""

_SERVICE_PROBE = _OS + _SERVICE_SMF + r"""
if [ "$SM_OS" = AIX ]; then
  sm_src
  d=""
  case "$S" in
    started) [ "$st" = active ] || d=" is $st, want active;" ;;
    stopped) [ "$st" = inoperative ] || d=" is $st, want inoperative;" ;;
  esac
  if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $N$d"; fi
  exit 0
fi
if [ "$SM_OS" = SunOS ]; then
  sm_smf
  d=""
  case "$E" in
    true) [ "$en" = true ] || d="$d is not enabled at boot;" ;;
    false) [ "$en" = false ] || d="$d is enabled at boot;" ;;
  esac
  case "$S" in
    started) [ "$st" = online ] || d="$d is $st, want online;" ;;
    stopped) [ "$st" = disabled ] || d="$d is $st, want disabled;" ;;
  esac
  if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $N$d"; fi
  exit 0
fi
command -v systemctl >/dev/null 2>&1 || { echo "service needs systemd (systemctl not found)" >&2; exit 4; }
en=$(systemctl is-enabled -- "$N" 2>/dev/null) || true
ac=$(systemctl is-active -- "$N" 2>/dev/null) || true
d=""
case "$E" in
  true) case "$en" in enabled|enabled-runtime|static|alias|indirect|generated) ;; *) d="$d is ${en:-not installed}, want enabled;" ;; esac ;;
  false) case "$en" in disabled|masked|masked-runtime|not-found|"") ;; *) d="$d is $en, want disabled;" ;; esac ;;
esac
case "$S" in
  started) [ "$ac" = active ] || d="$d is ${ac:-unknown}, want running;" ;;
  stopped) [ "$ac" != active ] || d="$d is running, want stopped;" ;;
esac
if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $N$d"; fi
"""

_SERVICE_ENFORCE = _OS + _SERVICE_SMF + r"""
set -e
if [ "$SM_OS" = AIX ]; then
  sm_src
  echo "$N is $st. ShiftMule reads SRC subsystems and does not start or stop one in this release: use startsrc or stopsrc yourself, then re-run" >&2
  exit 1
fi
if [ "$SM_OS" = SunOS ]; then
  sm_smf
  case "$st" in maintenance)
    echo "$N is in maintenance. ShiftMule does not clear it: read 'svcs -xv $N', fix the cause, run 'svcadm clear $N', then re-run" >&2; exit 1 ;;
  esac
  # -s waits until the service has settled, so the probe that follows is honest.
  case "$E:$S" in
    true:*) svcadm enable -s "$N" ;;
    false:*) svcadm disable -s "$N" ;;
    :started) svcadm enable -st "$N" ;;
    :stopped) svcadm disable -st "$N" ;;
  esac
  exit 0
fi
case "$E" in true) systemctl enable -- "$N" >/dev/null 2>&1 || systemctl enable -- "$N" ;; false) systemctl disable -- "$N" >/dev/null 2>&1 || systemctl disable -- "$N" ;; esac
case "$S" in started) systemctl start -- "$N" ;; stopped) systemctl stop -- "$N" ;; esac
"""


def _is_ssh(name) -> bool:
    return str(name) in SSH_UNITS or bool(SSH_FMRI_RE.search(str(name)))


def _lint_service(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "enabled", "state"), ("name",)):
        return
    _match(problems, where, body, "name", UNIT_RE, "a systemd unit name or an SMF FMRI")
    _choice(problems, where, body, "state", ("started", "stopped"))
    if "enabled" in body and not isinstance(body["enabled"], bool):
        problems.append("%s: enabled must be true or false" % where)
    if "enabled" not in body and "state" not in body:
        problems.append("%s: give 'enabled', 'state', or both" % where)
    if _is_ssh(body.get("name")) and (body.get("enabled") is False or body.get("state") == "stopped"):
        problems.append("%s: refusing to stop or disable %s: ShiftMule reaches the host over SSH" % (where, body["name"]))


def _plan_service(body, host) -> Plan:
    enabled = body.get("enabled")
    env = _assign(N=body["name"], E="" if enabled is None else str(bool(enabled)).lower(), S=body.get("state"))
    bits = [b for b in (None if enabled is None else ("enabled" if enabled else "disabled"), body.get("state")) if b]
    refuse = ""
    if _is_ssh(body["name"]) and (enabled is False or body.get("state") == "stopped"):
        refuse = "refusing to stop or disable %s: ShiftMule reaches the host over SSH" % body["name"]
    return Plan("%s: %s" % (body["name"], ", ".join(bits)), env + _SERVICE_PROBE, env + _SERVICE_ENFORCE, refuse=refuse)


# ---------------------------------------------------------------------------
# package
# ---------------------------------------------------------------------------
_PKG_DETECT = _OS + r"""
if [ "$SM_OS" = AIX ]; then echo "package has no form on AIX in this release: installp is not driven, and the Toolbox is not assumed (docs/unix-plan.md)" >&2; exit 4; fi
if [ "$SM_OS" = SunOS ] && command -v pkg >/dev/null 2>&1; then PM=ips
elif command -v dpkg-query >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v rpm >/dev/null 2>&1 && command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v rpm >/dev/null 2>&1 && command -v yum >/dev/null 2>&1; then PM=yum
else echo "package needs apt-get, dnf, yum, or IPS pkg on Solaris and illumos" >&2; exit 4; fi
if [ "$PM" != ips ]; then
  for p in "$@"; do
    case "$p" in */*) echo "'$p' is an IPS package name (it has a slash); this host installs with $PM" >&2; exit 4 ;; esac
  done
fi
has() {
  if [ "$PM" = ips ]; then pkg list -H -- "$1" >/dev/null 2>&1
  elif [ "$PM" = apt ]; then [ "$(dpkg-query -W -f='${db:Status-Status}' -- "$1" 2>/dev/null)" = installed ]
  else rpm -q -- "$1" >/dev/null 2>&1; fi
}
"""

_PKG_PROBE = _PKG_DETECT + r"""
d=""
for p in "$@"; do
  if has "$p"; then [ "$S" = absent ] && d="$d $p"; else [ "$S" = absent ] || d="$d $p"; fi
done
if [ -z "$d" ]; then echo SM_STATE=ok
elif [ "$S" = absent ]; then echo "SM_STATE=drift: installed, want absent:$d"
else echo "SM_STATE=drift: not installed:$d"; fi
"""

# IPS: --deny-new-be makes pkg refuse a change that would need a new boot
# environment (and so a reboot) instead of quietly creating one. No licence is
# accepted on the operator's behalf. Exit 4 from pkg means nothing to do.
# Exit 7 means another pkg client holds the image: a global zone and its zones
# take turns (seen on Solaris 11.4), so wait for the turn, up to a minute.
_PKG_ENFORCE = _PKG_DETECT + r"""
set -e
if [ "$PM" = ips ]; then
  n=0
  while :; do
    rc=0
    if [ "$S" = absent ]; then pkg uninstall --deny-new-be -- "$@" || rc=$?
    else pkg install --deny-new-be -- "$@" || rc=$?; fi
    [ "$rc" -eq 7 ] && [ "$n" -lt 6 ] || break
    n=$((n + 1))
    echo "pkg: the image is in use by another pkg client; waiting 10s (try $n of 6)" >&2
    sleep 10
  done
  [ "$rc" -ne 4 ] || rc=0
  exit "$rc"
elif [ "$PM" = apt ]; then
  if [ "$S" = absent ]; then DEBIAN_FRONTEND=noninteractive apt-get remove -y -- "$@"
  else DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -- "$@"; fi
else
  if [ "$S" = absent ]; then "$PM" -y remove -- "$@"; else "$PM" -y install -- "$@"; fi
fi
"""


def _lint_package(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "state"), ("name",)):
        return
    _choice(problems, where, body, "state", ("present", "absent"))
    names = body.get("name")
    for name in ([names] if isinstance(names, str) else names if isinstance(names, list) else []):
        if not _templated(name) and not (isinstance(name, str) and PACKAGE_RE.match(name)):
            problems.append("%s: %r is not a package name" % (where, name))
    if names is not None and not isinstance(names, (str, list)):
        problems.append("%s: name must be a package name or a list of them" % where)
    if body.get("state") == "absent":
        notes.append("%s: state: absent REMOVES packages (apt-get remove / dnf remove / pkg uninstall); "
                     "configuration files are kept, dependants may go with them" % where)
    else:
        notes.append("%s: installs packages with apt-get, dnf or yum (IPS pkg on Solaris and illumos); "
                     "needs --apply and passwordless sudo" % where)


def _plan_package(body, host) -> Plan:
    names = _names(body)
    state = body.get("state", "present")
    env = _assign(S=state) + "set -- %s\n" % " ".join(shlex.quote(n) for n in names)
    return Plan("%s: %s" % (state, " ".join(names)), env + _PKG_PROBE, env + _PKG_ENFORCE,
                probe_become=False, enforce_become=True)


# ---------------------------------------------------------------------------
# user / group
# ---------------------------------------------------------------------------
_USER_PROBE = _linux_only("user") + r"""
pw=$(getent passwd -- "$N") || true
if [ -z "$pw" ]; then
  if [ "$S" = absent ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: user $N does not exist"; fi
  exit 0
fi
if [ "$S" = absent ]; then echo "SM_STATE=drift: user $N exists"; exit 0; fi
d=""
if [ -n "$SH" ]; then cur=$(printf '%s' "$pw" | cut -d: -f7); [ "$cur" = "$SH" ] || d="$d shell is $cur, want $SH;"; fi
if [ "$NEED_SHADOW" = 1 ]; then
  sd=$(getent shadow -- "$N" 2>/dev/null) || true
  [ -n "$sd" ] || { echo "cannot read the shadow entry for $N (use become: true)" >&2; exit 4; }
  f() { printf '%s' "$sd" | cut -d: -f"$1"; }
  if [ "$S" = locked ]; then case "$(f 2)" in '!'*|'*'*) ;; *) d="$d password is not locked;" ;; esac; fi
  [ -z "$MIN" ] || [ "$(f 4)" = "$MIN" ] || d="$d min_days is $(f 4), want $MIN;"
  [ -z "$MAX" ] || [ "$(f 5)" = "$MAX" ] || d="$d max_days is $(f 5), want $MAX;"
  [ -z "$WARN" ] || [ "$(f 6)" = "$WARN" ] || d="$d warn_days is $(f 6), want $WARN;"
  [ -z "$INACT" ] || [ "$(f 7)" = "$INACT" ] || d="$d inactive is $(f 7), want $INACT;"
fi
if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $N:$d"; fi
"""

_USER_ENFORCE = r"""
set -e
if [ "$S" = absent ]; then
  if getent passwd -- "$N" >/dev/null; then userdel -- "$N"; fi
  exit 0
fi
if ! getent passwd -- "$N" >/dev/null; then
  set --
  [ -z "$SH" ] || set -- "$@" -s "$SH"
  # useradd refuses to create its own group when one of that name already exists.
  if getent group -- "$N" >/dev/null; then set -- "$@" -g "$N"; fi
  useradd "$@" -- "$N"
fi
[ -z "$SH" ] || usermod -s "$SH" -- "$N"
[ "$S" != locked ] || usermod -L -- "$N"
[ -z "$MIN" ] || chage -m "$MIN" -- "$N"
[ -z "$MAX" ] || chage -M "$MAX" -- "$N"
[ -z "$WARN" ] || chage -W "$WARN" -- "$N"
[ -z "$INACT" ] || chage -I "$INACT" -- "$N"
"""

_AGEING = ("min_days", "max_days", "warn_days", "inactive")


def _lint_user(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "state", "shell") + _AGEING, ("name",)):
        return
    _match(problems, where, body, "name", ACCOUNT_RE, "an account name")
    _choice(problems, where, body, "state", ("present", "absent", "locked"))
    shell = body.get("shell")
    if shell is not None and not _templated(shell) and not (isinstance(shell, str) and shell.startswith("/")):
        problems.append("%s: shell must be an absolute path" % where)
    for key in _AGEING:
        value = body.get(key)
        if value is not None and not _templated(value) and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            problems.append("%s: %s must be a whole number of days" % (where, key))
    needs_root = body.get("state") == "locked" or any(body.get(k) is not None for k in _AGEING)
    if needs_root and not task.get("become"):
        notes.append("%s: reading lock state and password ageing needs root; add become: true" % where)
    if body.get("state") == "absent":
        notes.append("%s: state: absent deletes the account (userdel); its home directory is kept" % where)


def _plan_user(body, host) -> Plan:
    state = body.get("state", "present")
    need = state == "locked" or any(body.get(k) is not None for k in _AGEING)
    env = _assign(N=body["name"], S=state, SH=body.get("shell"), NEED_SHADOW="1" if need else "0",
                  MIN=body.get("min_days"), MAX=body.get("max_days"), WARN=body.get("warn_days"),
                  INACT=body.get("inactive"))
    bits = [state] + ["%s=%s" % (k, body[k]) for k in ("shell",) + _AGEING if body.get(k) is not None]
    refuse = ""
    if state in ("absent", "locked") and str(body["name"]) == str(host.user):
        refuse = "refusing to lock or delete %s: it is the account ShiftMule logs in as on %s" % (body["name"], host.name)
    return Plan("user %s: %s" % (body["name"], ", ".join(bits)), env + _USER_PROBE, env + _USER_ENFORCE, refuse=refuse)


_GROUP_PROBE = _linux_only("group") + r"""
gr=$(getent group -- "$N") || true
if [ -z "$gr" ]; then
  if [ "$S" = absent ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: group $N does not exist"; fi
  exit 0
fi
if [ "$S" = absent ]; then echo "SM_STATE=drift: group $N exists"; exit 0; fi
cur=$(printf '%s' "$gr" | cut -d: -f3)
if [ -n "$GID" ] && [ "$cur" != "$GID" ]; then echo "SM_STATE=drift: group $N has gid $cur, want $GID"; else echo SM_STATE=ok; fi
"""

_GROUP_ENFORCE = r"""
set -e
if [ "$S" = absent ]; then
  if getent group -- "$N" >/dev/null; then groupdel -- "$N"; fi
  exit 0
fi
if ! getent group -- "$N" >/dev/null; then
  if [ -n "$GID" ]; then groupadd -g "$GID" -- "$N"; else groupadd -- "$N"; fi
elif [ -n "$GID" ]; then groupmod -g "$GID" -- "$N"; fi
"""


def _lint_group(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "state", "gid"), ("name",)):
        return
    _match(problems, where, body, "name", ACCOUNT_RE, "a group name")
    _choice(problems, where, body, "state", ("present", "absent"))
    gid = body.get("gid")
    if gid is not None and not _templated(gid) and (isinstance(gid, bool) or not isinstance(gid, int) or gid < 0):
        problems.append("%s: gid must be a whole number" % where)


def _plan_group(body, host) -> Plan:
    state = body.get("state", "present")
    env = _assign(N=body["name"], S=state, GID=body.get("gid"))
    return Plan("group %s: %s" % (body["name"], state), env + _GROUP_PROBE, env + _GROUP_ENFORCE)


# ---------------------------------------------------------------------------
# mount
# ---------------------------------------------------------------------------
_MOUNT_PROBE = _linux_only("mount") + r"""
command -v findmnt >/dev/null 2>&1 || { echo "mount needs findmnt (util-linux)" >&2; exit 4; }
missing() { have=",$1,"; out=""; for o in $(printf '%s' "$O" | tr ',' ' '); do case "$have" in *",$o,"*) ;; *) out="$out $o" ;; esac; done; printf '%s' "$out"; }
live=$(findmnt -n -o OPTIONS -M "$P" 2>/dev/null | tail -n 1) || true
if [ -z "$live" ]; then echo "SM_STATE=drift: $P is not a separate mount"; exit 0; fi
d=""
m=$(missing "$live"); [ -z "$m" ] || d="$d mounted without:$m;"
tab=$(findmnt -s -n -o OPTIONS -M "$P" 2>/dev/null | tail -n 1) || true
if [ -z "$tab" ]; then d="$d no /etc/fstab entry;"; else m=$(missing "$tab"); [ -z "$m" ] || d="$d fstab lacks:$m;"; fi
if [ -z "$d" ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $P$d"; fi
"""

_MOUNT_ENFORCE = r"""
set -e
F=/etc/fstab
findmnt -n -M "$P" >/dev/null 2>&1 || { echo "$P is not a separate mount; ShiftMule does not create mounts" >&2; exit 1; }
[ -n "$(findmnt -s -n -o OPTIONS -M "$P" 2>/dev/null)" ] || { echo "$P has no /etc/fstab entry; add one by hand, then re-run" >&2; exit 1; }
cp -p -- "$F" "$F.shiftmule.bak"
T=$(mktemp "$F.shiftmule.XXXXXX")
trap 'rm -f "$T"' EXIT
P="$P" O="$O" awk 'BEGIN{p=ENVIRON["P"];n=split(ENVIRON["O"],want,",")}
  /^[[:space:]]*#/||NF<4{print;next}
  $2==p{have=","$4",";for(i=1;i<=n;i++)if(index(have,","want[i]",")==0){$4=$4","want[i];have=","$4","}}
  {print}' "$F" > "$T"
chmod --reference="$F" "$T"
mv -f -- "$T" "$F"
trap - EXIT
if command -v restorecon >/dev/null 2>&1; then restorecon "$F" 2>/dev/null || true; fi
if ! mount -o remount -- "$P"; then
  cp -p -- "$F.shiftmule.bak" "$F"
  echo "remount of $P failed; /etc/fstab restored from $F.shiftmule.bak" >&2
  exit 1
fi
"""


def _lint_mount(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("path", "options"), ("path", "options")):
        return
    path = body.get("path")
    if not _templated(path) and not (isinstance(path, str) and path.startswith("/")):
        problems.append("%s: path must be an absolute mount point" % where)
    options = body.get("options")
    if not isinstance(options, list):
        problems.append("%s: options must be a list, e.g. [nodev, nosuid, noexec]" % where)
        return
    for opt in options:
        if not _templated(opt) and not (isinstance(opt, str) and MOUNT_OPT_RE.match(opt)):
            problems.append("%s: %r is not a mount option" % (where, opt))
    notes.append("%s: edits /etc/fstab (backup: /etc/fstab.shiftmule.bak) and remounts %s; "
                 "it only adds options to an existing entry" % (where, path))


def _plan_mount(body, host) -> Plan:
    opts = ",".join(str(o) for o in body["options"])
    env = _assign(P=body["path"], O=opts)
    return Plan("%s mounted with %s" % (body["path"], opts), env + _MOUNT_PROBE, env + _MOUNT_ENFORCE)


_LINT = {"file": _lint_file, "line": _lint_line, "sysctl": _lint_sysctl, "service": _lint_service,
         "package": _lint_package, "user": _lint_user, "group": _lint_group, "mount": _lint_mount}
_PLAN = {"file": _plan_file, "line": _plan_line, "sysctl": _plan_sysctl, "service": _plan_service,
         "package": _plan_package, "user": _plan_user, "group": _plan_group, "mount": _plan_mount}


def lint_resource(kind: str, problems: list[str], notes: list[str], where: str, body, task: dict) -> None:
    _LINT[kind](problems, notes, "%s: %s" % (where, kind), body, task)


def plan_resource(kind: str, body: dict, host) -> Plan:
    plan = _PLAN[kind](body, host)
    # The scripts cannot see the control node's environment, so the preview
    # switch travels with them. Off, an AIX host refuses at the first line.
    switch = "SM_AIX_PREVIEW=%d\n" % (1 if aix_preview() else 0) + _AIX_GATE
    plan.probe, plan.enforce = switch + plan.probe, switch + plan.enforce
    return plan


def parse_state(stdout: str) -> tuple[str, str]:
    """``("ok" | "drift" | "error", reason)`` from a probe's output."""
    for line in reversed(stdout.strip().splitlines()):
        if line.startswith("SM_STATE=ok"):
            return "ok", ""
        if line.startswith("SM_STATE=drift"):
            return "drift", line.split(":", 1)[1].strip().rstrip(";") if ":" in line else "differs"
    return "error", "the probe printed no state"
