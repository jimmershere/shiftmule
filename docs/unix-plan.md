# Solaris, illumos and AIX: what works, and the plan

**Solaris 11.4 and illumos: limited support.** A first slice of ShiftMule runs
on Oracle Solaris 11.4 (x86_64) and on OmniOS: census, `shell`, `sync`,
`fetch`, `file`, `line`, SMF services and IPS packages. Each of those is run
against a real machine of each kind on every change. Everything else is
refused by name before a run touches the host.

**AIX 7.2 and 7.3: census only.** ShiftMule can *read* an AIX host, and every
task but `shell` is refused there by name. Nothing has been run against a real
AIX LPAR. A first slice is written and waits behind a switch that is off, with
a lab ready for the day an LPAR is on the bench.

This is a separate conversation from Linux. Oracle Linux is RHEL-shaped and is
simply supported: see [Supported systems](platforms.md).

```bash
shiftmule yard platforms
```

```
  platform               tier         census       shell        copy         file / line  service      package      user / group
  Linux (GNU, systemd)   supported    yes          yes          yes          yes          yes          yes          yes
  Solaris 11.4           limited      yes          yes          yes          yes          yes          yes          refused
  illumos (OmniOS)       limited      yes          yes          yes          yes          yes          yes          refused
  AIX 7.2 / 7.3          census-only  yes          planned      planned      planned      read-only    no           no
  Other (not tested)     untested     yes          no           no           no           no           no           no
```

`yes` has a real machine behind it. `refused` means a task of that type stops
with a message that names it. `planned` is in this plan and not implemented.

## What was run, and on what

| Machine | What it is | Where |
| --- | --- | --- |
| Oracle Solaris 11.4.90 (CBE), x86_64, global zone | `ID=solaris`, `VERSION_ID=11.4`, SMF, IPS, ksh93 as `/bin/sh` | [sunos lab](lab-sunos.md), and CI on every change |
| The same machine, non-global zone `z1` (`solaris` brand) | Its own `sshd`, its own IPS image, shared IP stack | [sunos lab](lab-sunos.md) |
| OmniOS r151060 (illumos), x86_64 | `ID=omnios`, SMF, IPS, ksh93 as `/bin/sh` | [sunos lab](lab-sunos.md), and CI on every change |

All three are virtual machines under QEMU/KVM. No SPARC machine, no bare
metal, no kernel zone, no Solaris 11.3 or older and no illumos distribution
other than OmniOS has been on the other end of SSH. `shiftmule yard census`
says so on a host outside that list, and `run` warns and goes ahead.

On each machine the lab runs, in order: census; the contract; a Linux playbook
that must be refused; the change gate; an apply of `file`, `sync`, `line`
(with `sshd -t` validation), an IPS `package` and an SMF `service`; a second
apply that must change nothing; an assessment; drift made by hand and found;
the repair; then `rsync` is removed with IPS and the same copy goes by tar,
compared by SHA-256; and an evidence pack.

## What the real machines taught

The plan was written before any SunOS machine had answered. These are the
places where the machines disagreed with it, or with the first draft of the
code. They are kept here because a postcard that only shows the successes is
not a postcard.

- **`rsync` and GNU tools are there after all.** The plan assumed neither is in
  a base Solaris install. On 11.4.90 a freshly installed `solaris` brand zone
  has `rsync`, `sha256sum`, GNU `stat`, `bash` and `sudo`. They come from
  packages (`network/rsync`, `file/gnu-coreutils`) that an administrator can
  remove, so ShiftMule relies on none of them: `file` and `line` use POSIX
  tools on SunOS whether GNU `stat` is installed or not, and the copy falls
  back to tar when the census says `rsync` is gone.
- **`getconf NPROCESSORS_ONLN` does not exist on Solaris 11.4.** The census
  printed `nproc=unknown`. It now counts `psrinfo` lines there.
- **`uname -m` is `i86pc`.** That is the hardware class. The census reports
  `isainfo -n` on SunOS: `amd64`.
- **`svcprop -p general/enabled` is wrong on illumos.** After a persistent
  `svcadm disable`, OmniOS still answered `true` (it reads the running
  snapshot); Solaris 11.4 answered `false`. `svcprop -c` is right on both, and
  that is what the `service` probe uses.
- **A global zone and its zones cannot run `pkg` at the same time.** With
  `--forks`, `pkg install` in the global zone failed with exit 7 (*the image
  is in use by another package client*) while the zone was installing. The
  `package` task waits for its turn, up to a minute, then fails.
- **`digest` is core, `sha256sum` is optional.** Both exist on the lab
  machines. On a SunOS kernel the census and the tar copy ask for `digest`
  first, because it is the one that cannot be uninstalled.
- **Solaris `sed` has no `-i`.** Nothing in ShiftMule used it; the lab's own
  drift step did, and was rewritten.

## The rules on Solaris and illumos

ShiftMule does not pretend SMF is systemd or IPS is apt. A playbook written
for Linux does not run unchanged, and the parts that cannot run are named
before anything does.

**Take a census first.** `shiftmule yard census` is how ShiftMule learns that
a host is SunOS. The tasks themselves ask the host what it is, so they are
right with or without a postcard; but the pre-flight check and the tar copy
both read the postcard, and without one a host with no `rsync` fails the copy
with a message telling you to take a census.

| Task | On Solaris 11.4 and illumos |
| --- | --- |
| `shell` | `bash -c` where the host has bash (both do by default); `/bin/sh` (ksh93) when the census says it has none. |
| `sync` | `rsync` when the host has it. When the census shows no `rsync`: [tar over ssh](#copy-without-rsync). |
| `fetch` | `rsync` when the host has it. Otherwise one regular file through `cat`, written owner-only (`0600`) because `cat` carries no mode; a directory is refused. |
| `file`, `line` | POSIX tools only: `ls -ld` and XPG4 `awk`, no GNU `stat`, no `chmod --reference`. `line` refuses a symbolic link instead of replacing it with a file. |
| `service` | SMF. [See below](#services-are-fmris). |
| `package` | IPS. [See below](#packages-are-ips). |
| `sysctl`, `mount`, `user`, `group` | Refused: *Linux only*. Use a `shell` task. |
| `become` | `sudo -n`, as on Linux. `pfexec` is not used. |

### Services are FMRIs

```yaml
- name: cron is enabled and running
  service: {name: "svc:/system/cron:default", enabled: true, state: started}
  become: true
```

- **The name must be an FMRI with a colon** that matches exactly one instance:
  `svc:/system/cron:default` or `system/cron:default`. `cron`, `cron.service`
  and a pattern that matches two instances are refused. ShiftMule does not map
  unit names onto FMRIs.
- **`svcadm enable` both enables at boot and starts.** So:
  - `enabled: true` runs `svcadm enable -s`; `enabled: false` runs
    `svcadm disable -s`. Persistent, and the service starts or stops now.
  - `state: started` or `state: stopped` **alone** is a temporary change
    (`svcadm enable -st` / `disable -st`): it lasts until the next boot and
    leaves the boot setting as it was.
  - Give both and they must agree. `enabled: true` with `state: stopped` has
    no clean SMF form and is refused.
- **Maintenance is reported, not cleared.** A service in `maintenance` fails
  the task with the command to read why (`svcs -xv`). Clearing it is yours.
- `svc:/network/ssh:default` cannot be stopped or disabled, as with `sshd` on
  Linux.

### Packages are IPS

```yaml
- name: watch is installed
  package: {name: shell/watch}
```

- Names are IPS names. One with a slash (`network/rsync`) is refused on a
  Linux host rather than handed to `apt-get`.
- **No boot environment.** `pkg install` and `pkg uninstall` run with
  `--deny-new-be`. A change that would need a new boot environment, and so a
  reboot, is refused by `pkg` and the task fails. ShiftMule never creates one
  quietly.
- **No licence is accepted for you.** A package that needs `--accept` fails.
- Exit 4 from `pkg` (*nothing to do*) is success. Exit 7 (*image in use*) is
  waited out for up to a minute.
- In a global zone `pkg` also checks its zones; that is Solaris, not
  ShiftMule. Zones are separate hosts in the inventory with their own images.

### Copy without rsync

When the census says a Solaris or illumos host has no `rsync`, `sync` does
this instead:

1. Lists what to copy with the **control node's** `rsync --dry-run`, so `src`,
   a trailing slash and every `exclude` pattern mean what they always mean.
2. Asks the host, in one ssh, what it has: for each name a type and, for a
   file, its SHA-256 from `digest`.
3. Sends only what differs, as one ustar stream from Python's `tarfile` into
   `tar xpof -` on the host.
4. Asks again and compares. `changed` is something it saw.

```
  ✔ copied ./files/ -> sol114z1:/etc/shiftmule-lab with tar (1 of 4 item(s) sent, each checked with digest)
```

What it does not do:

- **`delete: true`.** The tar copy never removes a file. The pre-flight check
  refuses the host; install `rsync` there or drop `delete`.
- Fix the mode of a file whose content already matches. Use a `file` task.
- Replace a file atomically. `tar` writes in place.
- Replace a directory with a file or the other way round. It stops and says.
- Carry ownership. Files belong to the account that unpacks them: the login
  user, or root under `become`.

### Refused by name

`run` reads each host's postcard and, before opening a connection, names every
task that has no form there. Such a host is skipped like a contract refusal:
the others run, `--strict-contract` makes it an error, and a run that skipped
every host exits `4`.

```
── Platform — what each host's census says about this playbook
  ✘ sol114: fleetops group exists: group is Linux only and has no form on Solaris 11.4
  ✘ sol114: cron is running: 'cron.service' is not an SMF service: on this host a name must be an FMRI with a colon, such as network/ssh:default
  ✘ sol114: forwarding is off: sysctl is Linux only and has no form on Solaris 11.4
```

The tasks refuse the same things themselves on the host, so a missing or stale
postcard costs a clear failure, not a wrong change.

A task with a `when:` is left out of this check. In a playbook that serves
Linux and Solaris hosts, guard the Linux-only tasks and the run decides, host
by host, whether each applies.

## One ladder, still no agent

| Need | Linux (GNU) | Solaris 11.4, illumos | AIX 7.2+ (planned) |
| --- | --- | --- | --- |
| SHA-256 | `sha256sum` | `digest -a sha256`, else `sha256sum`, else `openssl` | `cksum -h SHA256` (7.2 TL2+), else `openssl dgst -sha256` |
| Copy | `rsync` | `rsync`, else `tar` over ssh | `tar` over ssh |
| Service | `systemctl` | `svcs` / `svcadm` (SMF) | `lssrc` / `startsrc` (SRC) |
| Package | apt, dnf, yum | IPS `pkg` | `installp`, not the Toolbox |
| Shell | `bash` | `bash`, else ksh93 as `/bin/sh` | ksh |
| Identity | `/etc/os-release` | `/etc/os-release`, else `uname -v` | `oslevel -s`, `uname -L` |

## AIX 7.2 and 7.3

**Nothing in this section has run on AIX.** AIX is census only, and that is
all ShiftMule claims. What changed is that the first slice is now written,
tested against stand-in tools, and waiting behind a switch that is off, with a
lab that needs only a real LPAR to run.

ShiftMule should sit beside NIM as the runbook and the evidence, not instead
of NIM. OpenSSH on the LPAR is the operator's prerequisite.

### What happens on an AIX host today

- `shiftmule yard census` reads it: `oslevel -s`, the LPAR name from
  `uname -L`, `powerpc` from `uname -p` (on AIX `uname -m` is a machine id).
- `shell` and `exec` run your command, under `/bin/sh` when the census shows
  no bash. That is your command, not ShiftMule's.
- **Every other task is refused by name before the run touches the host**:
  `AIX is census only in this release; file is not run there`. A copy to a
  host with no `rsync` is named too. Without a postcard, each task refuses on
  the host itself at its first line.

### The slice that is waiting

| Task | Written for AIX as | State |
| --- | --- | --- |
| `file`, `line` | The POSIX path Solaris uses: `ls -ld`, `awk`, `cp -p` | Runs on Solaris and illumos. Never on AIX |
| `sync` | Copy by tar when there is no `rsync`, compared with `cksum -h SHA256` (7.2 TL2 and later), else `openssl` | The rung is tried on the host, not assumed from the level. Never on AIX |
| `fetch` | One file through `cat` | Never on AIX |
| `service` | **Read only.** `lssrc -s NAME` says active or inoperative. `--assess` reports a difference; `--apply` refuses to act on one | Never on AIX |
| `package`, `user`, `group`, `sysctl`, `mount` | Refused. `installp` is not driven and the Toolbox is not assumed; `user` would need `mkuser` | By design |

Rules that come with it:

- A service name is an SRC subsystem name, such as `sshd`. A systemd unit name
  or an FMRI is refused.
- SRC has no enabled-at-boot switch of its own (that is `/etc/inittab` or an
  rc file), so `enabled` has no AIX form and is refused. Give `state` alone.
- ShiftMule never runs `startsrc` or `stopsrc`. No service change until someone
  who runs AIX has watched the read-only slice work.
- `become` is `sudo -n`, and AIX does not ship `sudo`. The slice is written to
  need none: log in as an account that may do the job.

### The switch

```bash
SHIFTMULE_AIX_PREVIEW=1 shiftmule run baseline.yml --apply
```

Set on the control node, for one command, it lets the slice above run on an
AIX host. It exists for one purpose: trying the slice on a real LPAR with
[the lab](lab-aix.md). Every run that connects with it on says so for each AIX
host. It changes nothing on any other kind of host, and it does not change
what is claimed: `shiftmule yard platforms` still says `census-only`.

### What a real LPAR has to answer

`lab/aix/lab.sh postcard` asks these and keeps every answer. They are the
places this was written from IBM's documentation instead of from a machine.

- Does `cksum -h SHA256` read standard input, and what exactly does it print?
- What does `lssrc -s sshd` print for an active and an inoperative subsystem,
  and what does it exit with for one that does not exist?
- Is `mktemp` there? Does `awk` have `ENVIRON`? Does `ls -ld --` work?
- Does `tar xpof -` unpack a ustar stream and leave the files with the user
  who unpacked them?
- What do `getconf _NPROCESSORS_ONLN` and `uname -p` say?
- What is on `PATH` for a command run over ssh?

Confidence: moderate for census and files, low for anything about services.

## Order of work

1. ~~Land Yard on Linux.~~ Done.
2. ~~Add Oracle Linux 8 and 9 to CI.~~ Done.
3. ~~Put the checksum and copy ladders behind census; test them with stubs.~~
   Done.
4. ~~A real Solaris 11.4 machine, global and non-global zone. Publish what it
   said, including the failures.~~ Done: this page and the
   [sunos lab](lab-sunos.md).
5. ~~Wire in the tar copy and the service-name rule, for Solaris.~~ Done, and
   SMF and IPS with them.
6. ~~Write the AIX slice and its lab, behind a switch that is off.~~ Done.
   Proved against stand-ins only.
7. **Borrow one AIX 7.3 LPAR.** Run `lab/aix`. Publish the postcards,
   including the failures.
8. Only then turn the slice on for AIX, and move it out of `census-only`.

## Out of scope

Agents. Ansible collections. `pfexec` and RBAC profiles. Boot environments.
Zone creation and zone networking. Kernel zones. SPARC until one is on the
bench. HMC and PowerVC. VIOS. WPARs. Any promise that a Linux playbook runs
unchanged.
