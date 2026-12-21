# Lab: six containers

A small fleet you can stand up in two minutes and throw away: six containers,
each running its own `sshd`, reached over real SSH with real `rsync`.

| Host | System | Why it is here |
| --- | --- | --- |
| `ol8` | Oracle Linux 8 | RHEL family, `dnf`, systemd |
| `ol9` | Oracle Linux 9 | RHEL family, `dnf`, systemd |
| `rocky9` | Rocky Linux 9 | RHEL family, to show Oracle Linux takes the same path |
| `ubuntu24` | Ubuntu 24.04 | Debian family, `apt-get`, systemd |
| `debian12` | Debian 12 | Debian family |
| `alpine320` | Alpine 3.20 | busybox, OpenRC, no `rsync`. It is here to be **refused** |

Five run systemd as PID 1, so `service` tasks manage real units. The lab is
also what CI runs on every pull request: `./lab.sh check`.

## What it proves, and what it does not

It proves that the commands on this page behave as shown against real
userlands: Oracle Linux 8 and 9, Rocky 9, Ubuntu 24.04, Debian 12.

It does not prove anything about:

- **Kernels.** Containers share the kernel of the machine running them. This
  is not the Unbreakable Enterprise Kernel, and no claim about UEK is made.
- **SELinux.** It is not running inside these containers.
- **Solaris, illumos or AIX.** A Linux container cannot run any of them.
  Solaris 11.4 and OmniOS have their own lab on real kernels:
  [Lab: Solaris 11.4 and illumos](lab-sunos.md).
- **Scale.** Six hosts on loopback say nothing about six hundred over a WAN.

## Start it

You need `podman` or `docker`, and `ssh`, `ssh-keygen`, `ssh-keyscan`, `rsync`.
CI runs the lab on both.

Five of the hosts run systemd as PID 1. podman has a mode for that and needs
nothing extra, rootless included. docker has none, so under docker the lab
starts those five `--privileged` with the host's cgroups. If that is more than
you want to grant on your machine, use podman.

```bash
cd lab/yard6
./lab.sh up                 # build six images, start six hosts, pin their host keys
eval "$(./lab.sh env)"      # point `shiftmule` at the lab, in this shell only
```

Everything the lab writes stays in `lab/yard6/`: the SSH key, the pinned host
keys and the inventory in `.work/`, the run records and ledger in
`.shiftmule/`. Your own `~/.ssh/known_hosts` is not touched.

## Walk through it

### 1. Can I reach them?

```bash
shiftmule ping
```

```
  6 reachable, 0 unreachable
```

### 2. What are they?

```bash
shiftmule yard census
```

```
══ shiftmule yard census — 6 host(s), read-only
  ✔ ol8        ol       8.10             init=systemd  pkg=dnf      sum=sha256sum
  ✔ ol9        ol       9.9              init=systemd  pkg=dnf      sum=sha256sum
  ✔ rocky9     rocky    9.9              init=systemd  pkg=dnf      sum=sha256sum
  ✔ ubuntu24   ubuntu   24.04            init=systemd  pkg=apt      sum=sha256sum
  ✔ debian12   debian   12               init=systemd  pkg=apt      sum=sha256sum
  ✔ alpine320  alpine   3.20.10          init=openrc   pkg=apk      sum=sha256sum  no rsync
── Summary
  6 answered, 0 did not. Nothing was written on any host.
```

Open `.shiftmule/census/census-*.csv` in a spreadsheet. That file is the one
to show someone who does not live in a terminal.

### 3. Who can take the baseline?

`baseline.yml` declares `needs: [rsync, sha256sum, systemctl]`.

```bash
shiftmule yard contract baseline.yml
```

```
  host       os                 rsync  sha256sum  systemctl  verdict
  ol8        ol 8.10            yes    yes        yes        pass
  ol9        ol 9.9             yes    yes        yes        pass
  rocky9     rocky 9.9          yes    yes        yes        pass
  ubuntu24   ubuntu 24.04       yes    yes        yes        pass
  debian12   debian 12          yes    yes        yes        pass
  alpine320  alpine 3.20.10     no     yes        no         REFUSED: missing rsync, systemctl
── Summary
  5 can take this playbook, 1 refused, 0 unknown. Nothing was changed.
```

Five can. One cannot, and you know which command it lacks before anything has
been changed.

### 4. Dry run

```bash
shiftmule run baseline.yml
```

Prints the matrix and every task as it would run. No host is contacted.

### 5. The gate

The lab has a `prod` profile that requires a change id. Create it once:

```bash
mkdir -p .shiftmule/profiles
printf 'policy:\n  require_change: true\n  change_pattern: "^CHG-[0-9]{4,}$"\n' > .shiftmule/profiles/prod.yaml
```

```bash
shiftmule --profile prod run baseline.yml --apply
```

```
  ✘ this project requires a change id for --apply (policy.require_change, profile prod). Re-run with --change ID (pattern: ^CHG-[0-9]{4,}$). Nothing was contacted or recorded.
```

### 6. Canary, then the fleet

```bash
shiftmule --profile prod run baseline.yml --apply --change CHG-10482 --limit ol9
shiftmule --profile prod run baseline.yml --apply --change CHG-10482 --forks 6
```

```
── Summary
  ✔ ol8              changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ ol9              ok          changed=0 ran=0 ok=6 skipped=0 ignored=0 failed=0
  ✔ rocky9           changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ ubuntu24         changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ debian12         changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ~ alpine320        skipped     missing rsync, systemctl
  1 host(s) skipped by the contract; the others ran.
```

`ol9` was the canary, so the fleet run finds it already correct. Alpine is
skipped by name. The first apply installs a package on each host, so it takes
most of a minute.

### 7. Someone changes a host by hand

```bash
./lab.sh drift ol8                       # sets PermitRootLogin yes on ol8
shiftmule run baseline.yml --assess --forks 6
echo $?
```

```
  ▲ ol8              drift       compliant=4 drift=1 not-assessed=1 skipped=0 failed=0
  ✔ ol9              compliant   compliant=5 drift=0 not-assessed=1 skipped=0 failed=0
  …
  ASSESSMENT — hosts were read, nothing was changed.
3
```

Exit `3`: drift. Repair it under the same change:

```bash
shiftmule --profile prod run baseline.yml --apply --change CHG-10482 --limit ol8
```

### 8. The record

```bash
shiftmule audit verify
shiftmule audit pack --change CHG-10482
```

```
[ok] audit ledger intact: 8 entr(y/ies), chain + Merkle consistent
[ok] evidence pack for CHG-10482: .shiftmule/audit/packs/CHG-10482.html
```

Open the HTML file in a browser. It names the change, the playbook, the
tasks, the five hosts applied and the one skipped, with the reason. It holds
no command output.

## The whole thing, unattended

```bash
./lab.sh check
```

Runs every step above with assertions and prints `yard6 check: PASS`. CI runs
exactly this.

## Stop it

```bash
./lab.sh down            # remove the containers
./lab.sh down --images   # and the six images
```

## Notes on the images

- The RHEL-family images set `/etc/shadow` to mode `0600`. That is a container
  artifact: RHEL ships it as `000` and relies on full root capabilities, which
  a rootless container does not grant, so PAM would refuse every login. A real
  host needs no such change.
- The Debian-family images keep their apt lists. A real host has them, and
  `package` does not run `apt-get update` for you.
- `cron` is `cronie`/`crond` on the RHEL family and `cron`/`cron` on the Debian
  family. The inventory says which each host is (`vars:`), and the baseline
  reads `{{ host.cron_package }}`. ShiftMule does not hide the difference.
