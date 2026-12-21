# Yard: census, contract, change stamp, evidence pack

Check the plan. Leave a record. **Know which hosts can take it.**

ShiftMule's resources assume a certain kind of host: GNU `stat`, `sha256sum`,
`systemctl`, a package manager it knows. On a mixed estate, a host that is not
that kind used to show up halfway through a change window, as a task error.
Yard moves that discovery to the front, where it reads as *this host cannot
run this playbook* and nothing has been touched yet.

It is four small things. All of them are optional, all of them run on the
control node, and the host still needs only a shell.

| Piece | Command | What you get |
| --- | --- | --- |
| [Census](#census) | `shiftmule yard census` | What each host is, in a file you can open as a spreadsheet. |
| [Contract](#contract) | `needs:` in a playbook, `shiftmule yard contract` | Which hosts have the commands a playbook relies on. The rest are skipped and named. |
| [Change stamp](#change-stamp) | `--change CHG-10482` | The change number on the run record. Optionally required. |
| [Evidence pack](#evidence-pack) | `shiftmule audit pack --change CHG-10482` | One HTML file for the auditor. |

A playbook with no `needs:` and a project with no `policy:` behave exactly as
they did before.

```bash
shiftmule yard census --forks 8
shiftmule yard contract playbooks/baseline.yml
shiftmule run playbooks/baseline.yml                 # dry run, prints the matrix
shiftmule run playbooks/baseline.yml --apply         # refused when require_change is on
shiftmule run playbooks/baseline.yml --apply --change CHG-10482
shiftmule audit pack --change CHG-10482
```

The output on this page was captured from the [yard6 lab](lab-yard6.md):
Oracle Linux 8 and 9, Rocky Linux 9, Ubuntu 24.04, Debian 12 and Alpine 3.20,
each a container running its own `sshd`. You can run it yourself.

## Census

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
  postcards: .shiftmule/census/census-20261220T123701Z.jsonl
  table:     .shiftmule/census/census-20261220T123701Z.csv
```

One POSIX `sh` script is piped to `sh -s` over the same SSH route a playbook
would use. It prints `key=value` lines and exits. **Nothing is written on the
host and nothing is installed.** The script is
[`src/shiftmule/yard/census.sh`](https://github.com/jimmershere/shiftmule/blob/main/src/shiftmule/yard/census.sh);
read it, or copy it to a host and run `sh census.sh` to see exactly what
ShiftMule would learn. It uses no `[[ ]]`, no arrays, no bash and no GNU-only
flags, so it runs under `dash`, busybox `ash` and `ksh`.

What a postcard holds:

| Fact | From |
| --- | --- |
| `os_id`, `os_version`, `os_like`, `os_build` | `/etc/os-release` (`os_build` is its `BUILD_ID`: on Solaris the update level, `11.4.90.0.0.212.0`); else `/etc/oracle-release`; else `oslevel -s`; else `uname` |
| `kernel`, `kernel_rel`, `arch` | `uname`. An Oracle UEK kernel string (`…el9uek…`) is kept as seen. On SunOS `arch` is `isainfo -n` (`amd64`), because `uname -m` there is the hardware class (`i86pc`). |
| `init`, `service_tool` | first of `systemctl`, `rc-service`, `svcs`, `lssrc` that exists |
| `pkg` | first of `dnf`, `yum`, `apt-get`, `apk`, `installp`, `pkg` that exists |
| `checksum_tool` | first of `sha256sum`, `sha256`, `digest`, `cksum`, `openssl` that exists. On a SunOS kernel `digest` is asked first: it is in the core system there. |
| `has_<command>` | `command -v`, for the commands above plus `rsync`, `tar`, `bash`, `sudo`, `python3` |
| `selinux` | `SELINUX=` in `/etc/selinux/config`, if that file exists |
| `zone`, `lpar` | `zonename` on Solaris and illumos; `uname -L` on AIX |
| `disk_avail_kb`, `nproc` | `df -Pk /`; `/proc/cpuinfo`, `getconf`, or `psrinfo` on Solaris |
| `clock_skew_sec` | worked out by the control node from the host's clock. Approximate: whole seconds. |

Unknown stays `unknown`. The census does not guess.

The control node keeps two files per census, both owner-only:

- `.shiftmule/census/census-<UTC>.jsonl` — one postcard per line, every fact.
- `.shiftmule/census/census-<UTC>.csv` — the columns a person reads first. A
  director can open it.

It also appends one `yard_census` event to the [audit ledger](audit-ledger.md):
the host count and the SHA-256 of the postcards file. No change id is needed.
A census does not mutate.

What a host prints is treated as untrusted input. Keys must match a fixed
pattern, values are stripped of control characters and capped at 200
characters, and a CSV cell that a spreadsheet would run as a formula is
neutralised.

## Contract

A playbook may say which commands it relies on:

```yaml
name: baseline
needs: [rsync, sha256sum, systemctl]
hosts: all
```

That is the whole contract. Omit `needs:` and nothing is checked.

```bash
shiftmule yard contract playbooks/baseline.yml
```

```
══ shiftmule yard contract — yard6-baseline
── Contract — needs: rsync, sha256sum, systemctl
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

The check is `command -v`, nothing cleverer. Where the answer comes from:

- **A census postcard from this shift** (12 hours by default, `--max-age` to
  change it), if it answers for every command in `needs:`. No second SSH
  session is opened.
- **Otherwise one read-only probe**: `command -v` for each command.
- `yard contract --probe` asks every host now, whatever the postcards say.

What `run` does with it:

| Mode | Contract behaviour |
| --- | --- |
| Dry run | Prints the matrix from census postcards. Opens **no socket**, so a host with no postcard reads `unknown`. |
| `--assess` | Checks, then reads only the hosts that passed. |
| `--apply` | Checks, then skips any host missing a command, says which command, and runs the others. |

A skipped host is not a failure and is not an SSH error. It is contacted at
most once, for the read-only question, and no task runs on it:

```
── Summary
  ✔ ol8              changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ ol9              changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ rocky9           changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ ubuntu24         changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ✔ debian12         changed     changed=6 ran=0 ok=0 skipped=0 ignored=0 failed=0
  ~ alpine320        skipped     missing rsync, systemctl
  1 host(s) skipped by the contract; the others ran.
```

Exit codes stay familiar:

| Situation | Exit |
| --- | --- |
| Every eligible host applied; skips are in the record | `0` |
| `--assess` found drift | `3` |
| `--strict-contract` and any host was skipped | `4` |
| Every host was skipped (nothing ran, so it is not a success) | `4` |
| A host failed or was unreachable | `1` (takes precedence) |

A stale postcard can be wrong: if someone removed `rsync` an hour after the
census, the contract will pass that host and the `sync` task will fail on it,
as it would have before. Use `yard contract --probe`, or take a new census, when
that matters.

## Change stamp

```bash
shiftmule run playbooks/baseline.yml --apply --change CHG-10482
```

`--change ID` puts the id on the run record and on the ledger event. That is
all it does by default, and it is never required unless you ask for that.

To require it, turn the gate on in a profile (`.shiftmule/profiles/prod.yaml`)
or in the project config:

```yaml
policy:
  require_change: true
  change_pattern: "^CHG-[0-9]{4,}$"
```

```bash
shiftmule --profile prod run playbooks/baseline.yml --apply
```

```
  ✘ this project requires a change id for --apply (policy.require_change, profile prod). Re-run with --change ID (pattern: ^CHG-[0-9]{4,}$). Nothing was contacted or recorded.
```

Exit `64`. The refusal happens before any host is contacted, before the
contract is checked and before anything is written: the ledger does not grow.

- **Off by default.** The ten-minute start does not grow a ticket field.
- **Exempt:** dry runs, `--assess` and `yard census`. They do not mutate.
- **Covered:** `run --apply` and `exec --apply`. A stamped `exec` is recorded
  without its command text.
- **Not covered:** plan-based `deploy`, which has its own controls
  (`require_plan_for_deploy`, `[access]`).
- **The whole id must match** `change_pattern`. With no pattern, an id is
  still limited to letters, digits and `. _ : -`, at most 64 characters,
  because it becomes a file name and a line in a report.
- **Fails closed.** A profile that does not exist, or a `policy:` block that
  cannot be read, refuses the apply. It is never treated as "off". A dry run
  or an unstamped `--assess` has nothing to gate and does not read the policy
  at all, so a broken policy file never stops you looking.

The id is a field on the existing ledger event. There is no second ledger and
no ticket-system integration: ShiftMule records the number you give it. It
does not check that the change exists or was approved.

## Evidence pack

```bash
shiftmule audit pack --change CHG-10482
```

```
[ok] evidence pack for CHG-10482: .shiftmule/audit/packs/CHG-10482.html
     one HTML file: change id, playbooks, task names, hosts applied and skipped, Merkle root.
     no command output, no variables, no file contents.
```

One self-contained HTML file, no scripts, no network requests. It holds:

- the change id and the playbooks run under it;
- every run: mode, start and finish time, exit code, task names and their
  control tags;
- hosts applied, hosts skipped **and why**, hosts failed;
- the ledger's Merkle root and chain head, and an inclusion proof per entry
  that anyone holding the ledger can check with `shiftmule audit prove`.

What it cannot hold: command output, variables, file contents. ShiftMule does
not record them, so there is nothing to leak.

The pack is only as good as the ledger, so the ledger is verified first:

- A ledger that does not verify produces **no pack** and exit `1`.
- A run record whose SHA-256 no longer matches the ledger is **named, not
  quoted**.
- A run record that has been pruned (`shiftmule gc`) is reported as pruned; the
  hosts applied and skipped still come from the ledger event itself.

Give an assessment the same `--change` and it appears in the pack as a
read-only run, which is a simple way to show the state after the change:

```bash
shiftmule run playbooks/baseline.yml --assess --change CHG-10482
```

## Tiers

The census also says which tier a host is in: `supported` (Linux with GNU tools
and systemd, Oracle Linux included), `limited` (Solaris 11.4 and illumos: a
first slice, with the rest refused by name), `census-only` (AIX 7.2 / 7.3:
ShiftMule reads it and claims nothing more) or `untested`.
`shiftmule yard platforms` prints the table. See
[Supported systems](platforms.md).

## What Yard does not do

- It installs nothing and writes nothing on a host. Census and contract read.
- It does not make a playbook portable. The contract exists so that "this
  Linux playbook runs unchanged on that other system" fails closed, early,
  with the missing command named.
- It does not add a scheduler, a second ledger or a service. Use `--limit` for
  the canary host, as before.
- It does not talk to a ticket system.

## Files

| Path | What |
| --- | --- |
| `.shiftmule/census/census-<UTC>.jsonl`, `.csv` | Postcards and the table. |
| `.shiftmule/runs/<id>/run.json` | The run record; now carries `change`, `needs` and a `note` on a skipped host. |
| `.shiftmule/audit/ledger.jsonl` | The ledger; a playbook event may carry `change`, `needs`, `applied`, `skipped`, `failed`. |
| `.shiftmule/audit/packs/<ID>.html` | Evidence packs. |

Outside a project (no `.shiftmule/` in the current directory) all of these
live under `$XDG_STATE_HOME/shiftmule/` instead, as run records always have.
