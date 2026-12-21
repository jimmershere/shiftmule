"""A ``sync`` for a host that has no rsync: compare by SHA-256, send with tar.

Used on Solaris 11.4 and illumos when the census says the host has no rsync
(:func:`shiftmule.yard.ladders.sync_method`). The host needs ``sh``, ``tar``
and one SHA-256 tool; nothing is installed.

What it does, in order:

1. **Lists** what to copy with the control node's own ``rsync --dry-run``, so
   ``src``, a trailing slash and every ``exclude`` pattern mean exactly what
   they mean in an rsync copy. rsync opens no connection for this.
2. **Asks the host** (one ssh) what it already has: for each name, whether it
   is a file, a directory, a link or missing, and each file's SHA-256.
3. **Sends only what differs**, as one ustar stream written by Python's
   ``tarfile`` into ``tar xpof -`` on the host.
4. **Asks again** and compares, so "changed" is something it saw, not assumed.

What it does not do, and says so instead of guessing:

* ``delete: true`` — it never removes a file. The pre-flight check refuses it.
* File mode on a file whose content already matches (use a ``file`` task).
* Atomic replacement: tar writes each file in place.
* Names with control characters, and anything that is not a file, a directory
  or a symbolic link.

Files arrive owned by the account that unpacks them: the login user, or root
under ``become``. Ownership on the control node is not carried across.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import stat
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field

from shiftmule.yard.ladders import SUM_FUNCTION

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class CopyError(Exception):
    """The copy cannot be done as asked. The message is for the operator."""


@dataclass(slots=True)
class Entry:
    rel: str            # path under the destination root, no leading slash
    local: str          # path on the control node
    kind: str           # F file | D directory | L symbolic link
    sha: str = ""       # F only
    link: str = ""      # L only


@dataclass(slots=True)
class Listing:
    entries: list[Entry] = field(default_factory=list)
    single: bool = False   # src is one file: dest may name the file itself


@dataclass(slots=True)
class Outcome:
    sent: int
    checked: int
    tool: str           # the SHA-256 tool the host used
    root: str           # the directory on the host the names are under


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def list_local(src: str, exclude: list[str] | None = None, timeout: float | None = None) -> Listing:
    """What rsync would copy from ``src``, as destination-relative names."""
    if not os.path.lexists(src.rstrip("/") or "/"):
        raise CopyError("src %s does not exist on the control node" % src)
    argv = ["rsync", "-a", "--dry-run", "--out-format=%n"]
    for pattern in exclude or []:
        argv += ["--exclude", str(pattern)]
    with tempfile.TemporaryDirectory(prefix="shiftmule-list-") as empty:
        try:
            proc = subprocess.run(argv + [src, empty + "/"], capture_output=True, text=True, timeout=timeout,
                                  stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CopyError("could not list %s with rsync on the control node: %s" % (src, exc))
    if proc.returncode != 0:
        raise CopyError("could not list %s: %s" % (src, (proc.stderr.strip().splitlines() or ["rsync failed"])[-1]))
    base = src if src.endswith("/") else os.path.dirname(src.rstrip("/")) or "."
    # A symbolic link is one thing to copy, whatever it points at: rsync -a
    # sends the link itself, so it is not looked through here either.
    listing = Listing(single=not src.endswith("/") and (os.path.islink(src) or not os.path.isdir(src)))
    for name in proc.stdout.splitlines():
        rel = name.rstrip("/")
        if rel in ("", "."):
            continue
        local = os.path.join(base, rel)
        if _CONTROL.search(rel) or not os.path.lexists(local):
            raise CopyError("%r: the tar copy does not carry names with control characters" % rel)
        if rel.startswith("/") or ".." in rel.split("/"):
            raise CopyError("%r is not a path under the source" % rel)
        mode = os.lstat(local).st_mode
        if stat.S_ISLNK(mode):
            listing.entries.append(Entry(rel, local, "L", link=os.readlink(local)))
        elif stat.S_ISDIR(mode):
            listing.entries.append(Entry(rel, local, "D"))
        elif stat.S_ISREG(mode):
            listing.entries.append(Entry(rel, local, "F", sha=_sha256(local)))
        else:
            raise CopyError("%s is not a file, a directory or a symbolic link; the tar copy does not carry it" % local)
    if not listing.entries:
        raise CopyError("nothing to copy from %s (everything is excluded, or it is empty)" % src)
    return listing


# Runs on the host. D is dest, ONE is 1 when src is a single file. Names arrive
# on stdin, one per line, relative to the root this script prints first.
_MANIFEST = SUM_FUNCTION + r"""
echo "SM_SUM=$SM_SUM"
# One file sent to a path that is not a directory names the file itself, as
# with rsync; a trailing slash always means a directory.
case "$D" in */) ONE=0 ;; esac
# A link sent to a path that is already a link replaces that link. Looking
# through it would put the second run's link somewhere the first run's is not.
NAMES=0
if [ "$ONE" = 1 ] && [ ! -d "$D" ]; then NAMES=1; fi
if [ "$ONE" = 1 ] && [ "$LNK" = 1 ] && [ -L "$D" ]; then NAMES=1; fi
if [ "$NAMES" = 1 ]; then
  R=$(dirname "$D"); echo "SM_ROOT=$R"; echo "SM_RENAME=1"
else
  R=$D; echo "SM_ROOT=$R"
  if [ -e "$R" ] && [ ! -d "$R" ]; then echo "$R exists on this host and is not a directory" >&2; exit 4; fi
fi
[ -d "$R" ] || { echo "SM_NOROOT=1"; exit 0; }
cd "$R" || exit 4
while IFS= read -r f; do
  if [ -L "$f" ]; then
    t=$(LC_ALL=C ls -l "./$f" | sed 's/^.* -> //')
    printf 'L\t%s\t%s\n' "$t" "$f"
  elif [ -d "$f" ]; then printf 'D\t\t%s\n' "$f"
  elif [ -f "$f" ]; then printf 'F\t%s\t%s\n' "$(sm_sum "$f")" "$f"
  elif [ -e "$f" ]; then printf 'O\t\t%s\n' "$f"
  else printf 'M\t\t%s\n' "$f"; fi
done
"""

_UNPACK = r"""
mkdir -p "$R" && cd "$R" && tar xpof -
"""


def _assign(**values) -> str:
    return "".join("%s=%s\n" % (k, shlex.quote(str(v))) for k, v in values.items())


def _run(argv: list[str], data, timeout: float | None) -> tuple[int, str, str]:
    """Run ``argv`` with ``data`` on stdin: bytes, or an open file to stream."""
    feed = {"input": data} if isinstance(data, bytes) else {"stdin": data}
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, **feed)
    except subprocess.TimeoutExpired:
        return 124, "", "shiftmule: timed out after %ss" % timeout
    except OSError as exc:
        return 127, "", "shiftmule: %s" % exc
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def _last(text: str, fallback: str) -> str:
    return (text.strip().splitlines() or [fallback])[-1]


@dataclass(slots=True)
class Remote:
    tool: str = ""
    root: str = ""
    rename: bool = False
    state: dict = field(default_factory=dict)   # rel -> (kind, sha-or-link-target)


def _manifest(wrap, dest: str, names: list[str], single: bool, timeout, link: bool = False) -> Remote:
    script = _assign(D=dest, ONE="1" if single else "0", LNK="1" if link else "0") + _MANIFEST
    rc, out, err = _run(wrap(script), ("\n".join(names) + "\n").encode("utf-8"), timeout)
    if rc != 0:
        raise CopyError(_last(err, "the host could not be read (rc=%d)" % rc))
    remote = Remote()
    missing_root = False
    for line in out.splitlines():
        if line.startswith("SM_SUM="):
            remote.tool = line[7:]
        elif line.startswith("SM_ROOT="):
            remote.root = line[8:]
        elif line == "SM_RENAME=1":
            remote.rename = True
        elif line == "SM_NOROOT=1":
            missing_root = True
        elif "\t" in line:
            kind, rest = line.split("\t", 1)
            value, _, rel = rest.rpartition("\t")
            remote.state[rel] = (kind, value)
    if not remote.root or not remote.tool:
        raise CopyError("the host did not answer the copy check")
    if missing_root:
        remote.state = {name: ("M", "") for name in names}
    elif set(remote.state) != set(names):
        raise CopyError("the host answered for %d of %d names; nothing was sent" % (len(remote.state), len(names)))
    return remote


def _differs(entry: Entry, name: str, remote: Remote) -> bool:
    kind, value = remote.state[name]
    if kind == "M":
        return True
    if kind != entry.kind:
        words = {"F": "a file", "D": "a directory", "L": "a symbolic link", "O": "a special file"}
        raise CopyError("%s/%s is %s on the host and %s here; the tar copy will not replace one with the other. "
                        "Remove it on the host, then re-run" % (remote.root.rstrip("/"), name, words.get(kind, kind),
                                                                words[entry.kind]))
    if entry.kind == "F":
        if not _HEX64.match(value):
            raise CopyError("the host's %s did not print a SHA-256 for %s" % (remote.tool, name))
        return value != entry.sha
    return entry.kind == "L" and value != entry.link


def copy(listing: Listing, dest: str, wrap, timeout: float | None = None) -> Outcome:
    """Bring ``dest`` on the host in line with ``listing``.

    ``wrap(script)`` returns the argv that runs a shell script on the host (the
    caller's ssh route, and sudo when the task says ``become``).
    """
    if not dest.startswith("/"):
        raise CopyError("dest %r must be an absolute path for a copy by tar" % dest)
    entries = listing.entries
    names = [e.rel for e in entries]
    remote = _manifest(wrap, dest, names, listing.single, timeout, link=listing.single and entries[0].kind == "L")
    if remote.rename:
        # One file sent to a path that is not a directory: dest is its new name.
        names = [os.path.basename(dest)]
        remote = _manifest(wrap, remote.root.rstrip("/") + "/", names, False, timeout)
    todo = [(e, n) for e, n in zip(entries, names) if _differs(e, n, remote)]
    if not todo:
        return Outcome(0, len(entries), remote.tool, remote.root)

    with tempfile.TemporaryFile() as spool:
        try:
            with tarfile.open(fileobj=spool, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                for entry, name in todo:
                    info = archive.gettarinfo(entry.local, arcname=name)
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    if info.islnk():
                        # A second hard link to a file already packed. The first
                        # may not be in this stream at all, so send it whole.
                        info.type, info.linkname, info.size = tarfile.REGTYPE, "", os.path.getsize(entry.local)
                    if entry.kind == "F":
                        with open(entry.local, "rb") as fh:
                            archive.addfile(info, fh)
                    else:
                        archive.addfile(info)
        except (ValueError, OSError) as exc:
            # ustar is what every tar reads. It has limits (name length, file size).
            raise CopyError("cannot pack %s for the tar copy: %s" % (dest, exc))
        spool.seek(0)
        rc, _, err = _run(wrap(_assign(R=remote.root) + _UNPACK), spool, timeout)
    if rc != 0:
        raise CopyError("tar on the host failed (rc=%d): %s" % (rc, _last(err, "no message")))

    after = _manifest(wrap, remote.root.rstrip("/") + "/", names, False, timeout)
    wrong = [n for e, n in todo if _differs(e, n, after)]
    if wrong:
        raise CopyError("after the copy %d item(s) still differ on the host, first: %s" % (len(wrong), wrong[0]))
    return Outcome(len(todo), len(entries), remote.tool, remote.root)


def fetch_file(wrap, src: str, dest: str, timeout: float | None = None) -> tuple[str, int]:
    """One regular file from a host without rsync: ``cat`` over ssh, written
    beside ``dest`` and moved into place. Returns ``(path written, bytes)``.

    The file arrives readable by its owner only (0600), from its first byte:
    ``cat`` carries no mode, and a file worth fetching from a server is not to
    be left world-readable by a local umask. Loosen it afterwards if you mean to."""
    script = _assign(P=src) + ('[ -f "$P" ] || { echo "$P is not a regular file on this host '
                               '(fetching a directory needs rsync on the host)" >&2; exit 4; }\ncat < "$P"\n')
    try:
        proc = subprocess.run(wrap(script), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise CopyError("timed out after %ss" % timeout)
    except OSError as exc:
        raise CopyError(str(exc))
    if proc.returncode != 0:
        raise CopyError(_last(proc.stderr.decode("utf-8", "replace"), "fetch failed (rc=%d)" % proc.returncode))
    target = os.path.join(dest, os.path.basename(src)) if dest.endswith("/") or os.path.isdir(dest) else dest
    os.makedirs(os.path.dirname(os.path.abspath(target)) or ".", exist_ok=True)
    # mkstemp creates the file 0600 and exclusively, so no other local user can
    # read it, or plant a link in its place, while it is being written.
    handle, partial = tempfile.mkstemp(prefix=os.path.basename(target) + ".shiftmule.", dir=os.path.dirname(os.path.abspath(target)))
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(proc.stdout)
        os.replace(partial, target)
    except OSError as exc:
        if os.path.exists(partial):
            os.unlink(partial)
        raise CopyError("could not write %s: %s" % (target, exc))
    return target, len(proc.stdout)
