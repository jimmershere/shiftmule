# Supported systems

What ShiftMule has been run on, how, and what it has not. A claim on this page
has a test behind it; where it does not, the page says so.

## Linux

ShiftMule manages Linux hosts that have `sshd`, a POSIX shell, GNU coreutils
and, for `sync` and `fetch`, `rsync`. The control node needs Python 3.12+.

| Family | Tested releases | How |
| --- | --- | --- |
| Debian family | Ubuntu 24.04, Debian 12 | [yard6 lab](lab-yard6.md) in CI: real `sshd`, `rsync`, `apt-get`, systemd |
| RHEL family, including Oracle Linux | Oracle Linux 8 and 9, Rocky Linux 9 | [yard6 lab](lab-yard6.md) in CI: real `sshd`, `rsync`, `dnf`, systemd. The test suite also runs **on** Oracle Linux 8 and 9 as the control node. |

Other distributions with the same tools should work, and
`shiftmule yard census` will tell you what a host has before you rely on it.

### Oracle Linux 8 and 9

Oracle Linux is RHEL-shaped: `dnf`, systemd, GNU coreutils, `sshd`. It takes
the same path as every other RHEL-family host. There is no Oracle-specific
code, and the census reads `ID=ol` from `/etc/os-release`.

What was run, on the official `oraclelinux:8` and `oraclelinux:9` images:

- **As a target**, over real SSH: `file`, `line` (with `sshd -t` validation),
  `group`, `package` (`dnf install`), `service` (systemd as PID 1), `sync`,
  `--assess`, drift and repair. Applying twice changes nothing the second time.
- **As a control node**: the full test suite under Python 3.12 from the
  distribution's own packages (`dnf install python3.12`).

What was **not** run, and is therefore not claimed:

- **The Unbreakable Enterprise Kernel.** Containers share the kernel of the
  machine running them, so the lab kernel is not UEK. Nothing in ShiftMule
  depends on the kernel flavour, and the census keeps a UEK version string
  (`…el9uek…`) as it sees it, but no UEK machine has been on the other end of
  SSH.
- **SELinux in enforcing mode.** The lab containers do not run SELinux. `line`
  and `mount` call `restorecon` on the file they replace when it exists; that
  path is covered by unit tests only.
- **`sysctl`, `mount` and `user` ageing** on Oracle Linux specifically. They are
  the same scripts as on any Linux, and are unit-tested, but the lab does not
  exercise them.

Things to know on a RHEL-family host:

- **`rsync` is not in a minimal install.** `sync` and `fetch` need it on the
  host: `dnf install rsync`. Put `needs: [rsync]` in the playbook and a host
  without it is named before the run instead of failing in the middle of it.
- **SELinux contexts.** ShiftMule has no SELinux resource and will not grow
  one. If a file you push needs a context it did not inherit, add a `shell`
  task that runs `restorecon` on it.
- **The firewall is firewalld**, not ufw. ShiftMule has no firewall resource on
  any distribution; use a `shell` task with `firewall-cmd`.
- **Python 3.12 for the control node** is `dnf install python3.12` on both
  releases; the platform `python3` (3.6 on 8, 3.9 on 9) is too old and is left
  alone. A source checkout then runs as is (`bin/shiftmule` finds `python3.12`
  and uses the bundled PyYAML), and so does the pip-free zipapp. Hosts being
  managed need no Python for playbooks.

## Solaris and AIX: census only

This is not Linux support with a different name, so it is not in the table
above. ShiftMule can **read** a Solaris 11.4 or AIX 7.2 / 7.3 host with
`shiftmule yard census`, and that is all it claims. It has never been run
against a real one. The framework for more exists as stubs; the state of it
and the order of work are in [Solaris and AIX: the plan](unix-plan.md).

```bash
shiftmule yard platforms     # what is supported, what is only planned, where the census put your hosts
```

## Not a fit today

- **Alpine and other non-GNU, non-systemd Linux.** The census works (the script
  is POSIX `sh`) but the resources assume GNU `stat` and systemd. Declare
  `needs:` and such a host is refused by name.
- **Windows**, and anything else not reachable by SSH.
