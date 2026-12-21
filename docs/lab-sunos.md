# Lab: Solaris 11.4 and illumos

A container cannot run a SunOS kernel, so this lab boots real ones under QEMU:
Oracle Solaris 11.4 with a global zone and a non-global zone, and OmniOS. They
are reached over real SSH, by a user that is not root, with `sudo -n`.

| Host | System | Why it is here |
| --- | --- | --- |
| `omni01` | OmniOS r151060 (illumos), x86_64 | SMF, IPS, ksh93 as `/bin/sh`. Free to download, no account |
| `sol114` | Oracle Solaris 11.4.90 (CBE), x86_64, global zone | The system the [Unix plan](unix-plan.md) asked for |
| `sol114z1` | The same machine, non-global zone `z1` | Its own `sshd` and its own IPS image. It gives up its `rsync` for the tar copy |

CI runs `./lab.sh check` against Solaris 11.4 and against OmniOS on every
pull request, each in a virtual machine started for the job.

## What it proves, and what it does not

It proves that the commands on this page behave as shown against a real
Solaris 11.4 kernel and a real illumos kernel: census under each system's own
`/bin/sh`, SMF through `svcs`, `svcprop` and `svcadm`, IPS through `pkg`, and
a copy with `tar` and `digest` when there is no `rsync`.

It does not prove anything about:

- **SPARC, or bare metal.** These are x86_64 virtual machines.
- **Solaris 11.3 and older, or other illumos distributions.** Not run.
- **Kernel zones, exclusive-IP zones, zones on shared storage.** One
  `solaris` brand zone with a shared IP stack.
- **A package that needs a boot environment.** The lab installs one small
  package that does not.
- **`pfexec`.** The lab user has `sudo`.
- **CI and the zone.** A zone takes minutes to install from Oracle's
  repository, so CI runs the global zone only. The zone runs on your machine.

## Oracle's licence

OmniOS is open source and the lab downloads it without asking.

Solaris is Oracle's software under Oracle's licence. The Common Build
Environment (CBE) release is free for development, testing and open-source
work, and not for production. The lab does not download it unless you say so:

```bash
LAB_SOLARIS=accept ./lab.sh up
```

That fetches a prebuilt image of Solaris 11.4.90 CBE (about 2.5 GB) from the
[anyvm-org/solaris-builder](https://github.com/anyvm-org/solaris-builder)
project, which installs it unattended from Oracle's own installer; it is the
image the `vmactions/solaris-vm` GitHub action boots. The lab checks the
unpacked image against a SHA-256 pinned in `lab.sh`.

That image is reachable by a private key published beside it. The lab uses the
key once, to install its own, and removes it from the machine. Everything
listens on `127.0.0.1` only.

To use an image you installed yourself from Oracle's media instead:

```bash
LAB_SOLARIS_IMAGE=/path/to/solaris.qcow2 LAB_SOLARIS_KEY=/path/to/root_key ./lab.sh up
```

Without either, `./lab.sh up` starts OmniOS alone.

## Start it

You need `qemu-system-x86_64` with KVM (`/dev/kvm` usable by you), `curl`,
`zstd`, `ssh`, `rsync`, and one of `genisoimage`, `mkisofs` or `xorriso`.
About 7 GB of RAM for all three hosts, and 10 GB of disk.

```bash
cd lab/sunos
LAB_SOLARIS=accept ./lab.sh up     # first time: downloads, boots, installs zone z1 (about 15 minutes)
eval "$(./lab.sh env)"             # point `shiftmule` at the lab, in this shell only
```

Later starts take about two minutes. Everything the lab writes stays in
`lab/sunos/`: images, disks, the SSH key, pinned host keys and the inventory
in `.work/`, run records and the ledger in `.shiftmule/`. Your own
`~/.ssh/known_hosts` is not touched.

On each machine the lab makes one account, `mule`, with no password, the lab's
public key, and passwordless `sudo`. That is the account ShiftMule logs in as.

| Variable | Meaning |
| --- | --- |
| `LAB_SOLARIS=accept` | Download the prebuilt Solaris image. |
| `LAB_SOLARIS_IMAGE`, `LAB_SOLARIS_KEY` | Use your own image and the key that logs in to it as root. |
| `LAB_ZONE=no` | Skip the non-global zone. |
| `LAB_IMAGE_DIR` | Keep images somewhere else. |
| `LAB_ACCEL=tcg` | Run without KVM. Slow. |

## Walk through it

### 1. What are they?

```bash
shiftmule yard census
```

```
  ✔ omni01    omnios   r151060          init=smf      pkg=pkg      sum=digest     zone=global
  ✔ sol114    solaris  11.4             init=smf      pkg=pkg      sum=digest     zone=global
  ✔ sol114z1  solaris  11.4             init=smf      pkg=pkg      sum=digest     zone=z1
  3 answered, 0 did not. Nothing was written on any host.
```

The census is one POSIX script piped to each host's own `/bin/sh`, which is
ksh93 on all three. Part of the zone's postcard:

```json
{"arch": "amd64", "checksum_tool": "digest", "hostname": "z1", "init": "smf", "kernel": "SunOS",
 "kernel_rel": "5.11", "nproc": "2", "os_build": "11.4.90.0.0.212.0", "os_id": "solaris",
 "os_version": "11.4", "pkg": "pkg", "service_tool": "svcs", "zone": "z1"}
```

```bash
shiftmule yard platforms          # every host is in the `limited` tier
```

### 2. A Linux playbook is refused by name

`refused.yml` has a `group`, a systemd unit name and a `sysctl`.

```bash
shiftmule run refused.yml --apply
```

```
── Platform — what each host's census says about this playbook
  ✘ sol114: fleetops group exists: group is Linux only and has no form on Solaris 11.4
  ✘ sol114: cron is running: 'cron.service' is not an SMF service: on this host a name must be an FMRI with a colon, such as network/ssh:default
  ✘ sol114: forwarding is off: sysctl is Linux only and has no form on Solaris 11.4

══ sol114  mule@127.0.0.1
  ~ skipped — fleetops group exists: group is Linux only and has no form on Solaris 11.4 (and 2 more). Nothing was run on this host.
```

Exit `4`: every host was skipped.

### 3. The baseline

`baseline.yml` declares `needs: [svcs, svcadm, pkg, tar]`, then: a directory
with owner, group and mode; a copy; one line in `sshd_config`, checked with
`sshd -t` before it replaces the file; an IPS package; an SMF service by FMRI.

```bash
shiftmule yard contract baseline.yml
shiftmule --profile prod run baseline.yml --apply --change CHG-20114 --limit omni01   # canary
shiftmule --profile prod run baseline.yml --apply --change CHG-20114 --forks 3
```

```
══ sol114z1  mule@127.0.0.1
── state directory exists
  · file: /var/lib/shiftmule-lab: directory, owner root, group sys, mode 0750 — was: /var/lib/shiftmule-lab does not exist
  ✔ file: /var/lib/shiftmule-lab: directory, owner root, group sys, mode 0750 (changed)
── release files are in place
  ✔ synced ./files/ -> sol114z1:/etc/shiftmule-lab (6 item(s) changed)
── sshd allows four tries  [NIST_SP_800_53:AC-7]
  ✔ line: /etc/ssh/sshd_config: has line 'MaxAuthTries 4' (changed)
── lab tool is installed
  · package: present: shell/watch — was: not installed: shell/watch
  ✔ package: present: shell/watch (changed)
── cron is enabled and running  [NIST_SP_800_53:CM-6]
  ✔ service: svc:/system/cron:default: enabled, started (already correct)
```

Run it again and nothing changes.

`sol114` and `sol114z1` are a global zone and its zone, and they run in
parallel here. IPS lets one `pkg` client at a time touch a global zone and its
zones, so one of them waits for its turn. The `package` task does that by
itself for up to a minute.

### 4. Drift

```bash
./lab.sh drift sol114                     # sets MaxAuthTries 9 and stops cron "just for now"
shiftmule run baseline.yml --assess
```

```
  ▲ line: /etc/ssh/sshd_config: has line 'MaxAuthTries 4' — DRIFT: the line is not in /etc/ssh/sshd_config (1 other line(s) match the pattern)
  ▲ service: svc:/system/cron:default: enabled, started — DRIFT: svc:/system/cron:default is disabled, want online
```

Exit `3`. Cron was stopped with `svcadm disable -t`, so it is still enabled at
boot; the probe reads the two apart and reports only what is wrong. Repair
with the same change id:

```bash
shiftmule --profile prod run baseline.yml --apply --change CHG-20114 --limit sol114
```

### 5. Copy without rsync

Solaris 11.4 ships `rsync`, so the lab takes it off the zone, with ShiftMule's
own `package` task, to show what happens on a host that has none.

```bash
shiftmule --profile prod run rsync-absent.yml --apply --change CHG-20114 --limit sol114z1
shiftmule yard census                     # the postcard now says has_rsync: no
shiftmule run baseline.yml --limit sol114z1
```

```
── release files are in place
  [dry-run] tar copy ./files/ -> sol114z1:/etc/shiftmule-lab  (the census shows no rsync on this host)
  [dry-run]   compares SHA-256 on both sides, then sends only what differs through: ssh … 'sudo -n bash -c '"'"'tar xpof -'"'"''
```

Change one copied file on the host by hand, then apply:

```
  ✔ copied ./files/ -> sol114z1:/etc/shiftmule-lab with tar (1 of 4 item(s) sent, each checked with digest)
```

One file went, because one file differed. Again:

```
  ~ ./files/ -> sol114z1:/etc/shiftmule-lab already in sync (4 item(s) compared with digest)
```

`files/notes.bak` never arrives: the playbook excludes `*.bak`, and the
control node's own `rsync` decides what goes whichever way it is carried.

A copy that deletes is refused, because the tar copy never removes a file:

```bash
shiftmule run mirror.yml --apply --limit sol114z1
```

```
  ✘ sol114z1: release files are mirrored: delete: true needs rsync on the host; the tar copy never removes a file
```

`fetch.yml` brings one file back through `cat`. Then put `rsync` back:

```bash
shiftmule --profile prod run rsync-present.yml --apply --change CHG-20114 --limit sol114z1
```

### 6. Evidence

```bash
shiftmule audit verify
shiftmule audit pack --change CHG-20114
```

One HTML file: the change id, the playbooks, task names, which hosts were
applied to and which were skipped and why, and the Merkle root.

## All of it, unattended

```bash
./lab.sh check
```

It runs every step above with assertions and prints `sunos check: PASS`. It
also asserts what the census must have seen: a SunOS kernel, SMF, `amd64`,
`ID=solaris` with `VERSION_ID=11.4` or `ID=omnios`, and the right zone name.

## Stop it

```bash
./lab.sh down            # stop the machines, keep their disks
./lab.sh down --disks    # and throw the disks away (the downloaded images stay)
```
