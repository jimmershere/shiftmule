# Solaris and AIX: the plan, and what exists today

**Status: census only.** ShiftMule can *read* a Solaris 11.4 or AIX 7.2 / 7.3
host. It does not manage one. Nothing on this page has been run against a real
Solaris machine or a real AIX LPAR; what exists is a framework and stubs, kept
honest by tests against stand-in tools.

This is a separate conversation from Linux. Oracle Linux is RHEL-shaped and is
simply supported: see [Supported systems](platforms.md).

## What exists today

| Piece | State |
| --- | --- |
| `shiftmule yard census` on Solaris and AIX | The script is POSIX `sh` and has branches for both (`uname`, `oslevel -s`, `zonename`, `uname -L`). **Tested with stub tools only.** |
| Platform tiers (`shiftmule yard platforms`) | Solaris and AIX are `census-only`. No verb except `census` says `yes`, and a test enforces that. |
| Checksum ladder | Selection and command building in `src/shiftmule/yard/ladders.py`. **Not wired into any task.** |
| Copy ladder (`tar` over ssh when `rsync` is absent) | A command builder. **Not wired into `sync`.** |
| Service-name rule (a unit name is not an FMRI or an SRC subsystem) | A function with tests. **Not wired into lint.** |
| A warning | `run --apply` on a host the census put in `census-only`, with no `needs:`, prints a warning. It does not stop the run. |

```bash
shiftmule yard platforms
```

```
  platform               tier         census       shell        copy         file / line  service      package      user / group
  Linux (GNU, systemd)   supported    yes          yes          yes          yes          yes          yes          yes
  Solaris 11.4           census-only  yes          planned      planned      planned      read-only    no           no
  AIX 7.2 / 7.3          census-only  yes          planned      planned      planned      read-only    no           no
  Other (not tested)     untested     yes          no           no           no           no           no           no
```

`planned` means it is in this plan and not implemented. `read-only` means the
plan is to read state and never change it until a real machine has been tested.

## What to do with such a host now

Put `needs:` in your playbooks. A Solaris or AIX host lacks `rsync`,
`sha256sum` and `systemctl`, so the [contract](yard.md#contract) refuses it by
name before anything runs. That is the intended behaviour: a Linux playbook
does not run unchanged on these systems, and the contract makes that fail
closed.

## One ladder, still no agent

Solaris and AIX share a problem the census names: the checksum tool and the
service tool are not the GNU ones, and `rsync` is not in the base install.
ShiftMule will not require the AIX Toolbox or the Solaris package that happens
to ship `rsync`.

| Need | Linux (GNU) | Solaris 11.4 | AIX 7.2+ |
| --- | --- | --- | --- |
| SHA-256 | `sha256sum` | `digest -a sha256` | `cksum -h SHA256` (7.2 TL2+), else `openssl dgst -sha256` |
| Copy | `rsync` | `tar` over ssh | `tar` over ssh |
| Service | `systemctl` | `svcs` / `svcadm` (SMF) | `lssrc` / `startsrc` (SRC) |
| Package | apt, dnf, yum | IPS `pkg` | `installp`, not the Toolbox |
| Shell | `sh` | ksh93 as `/bin/sh` | ksh |
| Identity | `/etc/os-release` | `/etc/os-release` or `uname` | `oslevel -s`, `uname -L` |

## Solaris 11.4

A Linux container cannot run Solaris, and parser fixtures do not count as a
port. The next real step needs a Solaris 11.4 x86 VM with one global zone and
one non-global zone.

- First slice: census, `shell`, file copy via `tar`. `line` may follow if it
  stays within POSIX `sed`.
- systemd unit names are not mapped onto SMF FMRIs. A `service` name on an SMF
  host must contain a colon.
- `become` stays `sudo -n` until someone who uses `pfexec` asks.
- The zone name is reported. A global zone's networking is not managed.

Confidence: moderate for reading the box, low for desired-state services.

## AIX 7.2 and 7.3

ShiftMule should sit beside NIM as the runbook and the evidence, not instead
of NIM. OpenSSH on the LPAR is the operator's prerequisite.

- `cksum -h SHA256` arrived in 7.2 TL2; an older box falls through to
  `openssl dgst -sha256`. The ladder checks the technology level.
- The LPAR name is recorded. It is the field a Power operator reads first.
- `user` stays Linux-only: stock AIX wants `mkuser` and `lsuser`.
- Services are SRC subsystems. A unit name is not a subsystem name.
- No service change until someone who runs AIX has watched it.

Confidence: moderate for census and files, low for service and package state.

## Order of work

1. ~~Land Yard on Linux.~~ Done.
2. ~~Add Oracle Linux 8 and 9 to CI.~~ Done.
3. ~~Put the checksum and copy ladders behind census; test them with stubs.~~
   Done. No claim follows from it.
4. Borrow one Solaris 11.4 VM and one AIX 7.3 LPAR. Publish the postcards,
   including the failures.
5. Only then wire in the `tar` copy and the service-name lint.
6. A release note that says read-only until that lab has an evidence pack.

## Out of scope

Agents. Ansible collections. HMC and PowerVC. VIOS. WPARs. Kernel zones. Any
promise that a Linux playbook runs unchanged.
