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

Drift reasons are written to the terminal only. They never contain file
content, because a config line may be a secret.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

RESOURCE_TYPES = ("file", "line", "sysctl", "service", "package", "user", "group", "mount")

CONTROL_RE = re.compile(r"^[A-Z][A-Z0-9_]*:[A-Za-z0-9][A-Za-z0-9().\-]*$")
MODE_RE = re.compile(r"^[0-7]{3,4}$")
SYSCTL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-/]*$")
UNIT_RE = re.compile(r"^[A-Za-z0-9@_.:\-]+$")
ACCOUNT_RE = re.compile(r"^[a-z_][a-z0-9_\-]*\$?$")
PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._:\-]*$")
MOUNT_OPT_RE = re.compile(r"^[a-z0-9_]+(=[A-Za-z0-9_.:\-]+)?$")
SSH_UNITS = {"ssh", "sshd", "ssh.service", "sshd.service", "ssh.socket", "sshd.socket"}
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
_FILE_PROBE = r"""
if [ ! -e "$P" ] && [ ! -L "$P" ]; then
  if [ "$S" = absent ]; then echo SM_STATE=ok; else echo "SM_STATE=drift: $P does not exist"; fi
  exit 0
fi
if [ "$S" = absent ]; then echo "SM_STATE=drift: $P exists"; exit 0; fi
T=$(stat -c %F -- "$P") || exit 4
d=""
case "$S" in
  file) case "$T" in regular*) ;; *) d="$d is a $T, not a file;" ;; esac ;;
  directory) [ "$T" = directory ] || d="$d is a $T, not a directory;" ;;
esac
if [ -n "$O" ]; then U=$(stat -c %U -- "$P"); [ "$U" = "$O" ] || d="$d owner is $U, want $O;"; fi
if [ -n "$G" ]; then U=$(stat -c %G -- "$P"); [ "$U" = "$G" ] || d="$d group is $U, want $G;"; fi
if [ -n "$M" ]; then U=$(stat -c %a -- "$P"); [ "$U" = "$M" ] || d="$d mode is $U, want $M;"; fi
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
_LINE_COUNT = r"""
count() {
  L="$L" R="$R" awk 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l{h++;next} r!=""&&$0~r{o++} END{printf "%d %d\n",h,o}' "$P"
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

_LINE_ENFORCE = r"""
set -e
if [ ! -f "$P" ]; then
  [ "$S" = absent ] && exit 0
  [ "$C" = 1 ] || { echo "$P does not exist; set create: true to create it" >&2; exit 1; }
  : > "$P"
fi
P=$(readlink -f -- "$P")
T=$(mktemp "$P.shiftmule.XXXXXX")
trap 'rm -f "$T"' EXIT
if [ "$S" = absent ]; then
  L="$L" R="$R" awk 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l||(r!=""&&$0~r){next} {print}' "$P" > "$T"
else
  L="$L" R="$R" awk 'BEGIN{l=ENVIRON["L"];r=ENVIRON["R"]} $0==l||(r!=""&&$0~r){if(!done){print l;done=1};next} {print} END{if(!done)print l}' "$P" > "$T"
fi
chmod --reference="$P" "$T"
chown --reference="$P" "$T" 2>/dev/null || true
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
_SYSCTL_PROBE = r"""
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
_SERVICE_PROBE = r"""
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

_SERVICE_ENFORCE = r"""
set -e
case "$E" in true) systemctl enable -- "$N" >/dev/null 2>&1 || systemctl enable -- "$N" ;; false) systemctl disable -- "$N" >/dev/null 2>&1 || systemctl disable -- "$N" ;; esac
case "$S" in started) systemctl start -- "$N" ;; stopped) systemctl stop -- "$N" ;; esac
"""


def _lint_service(problems, notes, where, body, task) -> None:
    if not _keys(problems, where, body, ("name", "enabled", "state"), ("name",)):
        return
    _match(problems, where, body, "name", UNIT_RE, "a systemd unit name")
    _choice(problems, where, body, "state", ("started", "stopped"))
    if "enabled" in body and not isinstance(body["enabled"], bool):
        problems.append("%s: enabled must be true or false" % where)
    if "enabled" not in body and "state" not in body:
        problems.append("%s: give 'enabled', 'state', or both" % where)
    if body.get("name") in SSH_UNITS and (body.get("enabled") is False or body.get("state") == "stopped"):
        problems.append("%s: refusing to stop or disable %s: ShiftMule reaches the host over SSH" % (where, body["name"]))


def _plan_service(body, host) -> Plan:
    enabled = body.get("enabled")
    env = _assign(N=body["name"], E="" if enabled is None else str(bool(enabled)).lower(), S=body.get("state"))
    bits = [b for b in (None if enabled is None else ("enabled" if enabled else "disabled"), body.get("state")) if b]
    refuse = ""
    if str(body["name"]) in SSH_UNITS and (enabled is False or body.get("state") == "stopped"):
        refuse = "refusing to stop or disable %s: ShiftMule reaches the host over SSH" % body["name"]
    return Plan("%s: %s" % (body["name"], ", ".join(bits)), env + _SERVICE_PROBE, env + _SERVICE_ENFORCE, refuse=refuse)


# ---------------------------------------------------------------------------
# package
# ---------------------------------------------------------------------------
_PKG_DETECT = r"""
if command -v dpkg-query >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v rpm >/dev/null 2>&1 && command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v rpm >/dev/null 2>&1 && command -v yum >/dev/null 2>&1; then PM=yum
else echo "package needs apt-get, dnf or yum on the host" >&2; exit 4; fi
has() {
  if [ "$PM" = apt ]; then [ "$(dpkg-query -W -f='${db:Status-Status}' -- "$1" 2>/dev/null)" = installed ]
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

_PKG_ENFORCE = _PKG_DETECT + r"""
set -e
if [ "$PM" = apt ]; then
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
        notes.append("%s: state: absent REMOVES packages (apt-get remove / dnf remove); "
                     "configuration files are kept, dependants may go with them" % where)
    else:
        notes.append("%s: installs packages with apt-get, dnf or yum; needs --apply and passwordless sudo" % where)


def _plan_package(body, host) -> Plan:
    names = _names(body)
    state = body.get("state", "present")
    env = _assign(S=state) + "set -- %s\n" % " ".join(shlex.quote(n) for n in names)
    return Plan("%s: %s" % (state, " ".join(names)), env + _PKG_PROBE, env + _PKG_ENFORCE,
                probe_become=False, enforce_become=True)


# ---------------------------------------------------------------------------
# user / group
# ---------------------------------------------------------------------------
_USER_PROBE = r"""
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


_GROUP_PROBE = r"""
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
_MOUNT_PROBE = r"""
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
    return _PLAN[kind](body, host)


def parse_state(stdout: str) -> tuple[str, str]:
    """``("ok" | "drift" | "error", reason)`` from a probe's output."""
    for line in reversed(stdout.strip().splitlines()):
        if line.startswith("SM_STATE=ok"):
            return "ok", ""
        if line.startswith("SM_STATE=drift"):
            return "drift", line.split(":", 1)[1].strip().rstrip(";") if ":" in line else "differs"
    return "error", "the probe printed no state"
