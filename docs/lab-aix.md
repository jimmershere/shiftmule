# Lab: waiting for an AIX LPAR

**ShiftMule has never run on AIX.** This lab is everything that can be made
ready before one is on the bench: the script, the playbooks, the assertions,
and the list of questions a real system has to answer.

AIX is IBM's, runs on Power, and has no free image, so the lab does not boot
one. It adopts a system you bring: an AIX 7.2 or 7.3 LPAR you can already
reach over ssh.

## What it does to your system

- It logs in as you. It needs no root and uses no `sudo`.
- Everything it writes is under `~/shiftmule-lab`. `./lab.sh clean` removes it.
- It reads the status of the `sshd` and `syslogd` subsystems with `lssrc`. It
  changes no subsystem: ShiftMule never runs `startsrc` or `stopsrc`.
- It installs nothing.

## Run it

Give the LPAR a `Host` entry in your own `~/.ssh/config`, then:

```bash
cd lab/aix
./lab.sh adopt aix01 my-lpar       # pins its host keys; compare the fingerprints it prints
./lab.sh postcard                  # ask the questions, keep every answer
./lab.sh check                     # the walkthrough, with assertions
./lab.sh clean
./lab.sh forget aix01               # drop it from the lab; nothing is done on the host
```

`adopt` refuses a system whose `uname -s` is not `AIX`. If the `Host` entry
lives in another file, name it: `LAB_SSH_CONFIG=/path/to/config ./lab.sh adopt …`.

`postcard` writes `.work/postcard-aix01.md`: the census, then each question
from [the plan](unix-plan.md#what-a-real-lpar-has-to-answer) with the command
as run and what came back, failures included. **That file is the thing to
publish**, whether or not the check passes.

## What the check does

1. Census: it must see an AIX kernel, a 7.2 or 7.3 level from `oslevel -s`,
   SRC, `powerpc`, and an LPAR name.
2. With the switch off, as it is for everyone: a baseline is refused by name,
   and nothing runs on the host. `shell` still runs.
3. It turns `SHIFTMULE_AIX_PREVIEW=1` on **for its own commands only**, and:
   - refuses a package, a group and `enabled: true` by name;
   - applies a directory, a copy, one line in a file, and reads `sshd`;
   - applies again and expects no change; assesses and expects compliance;
   - edits the line by hand, finds the drift, repairs it;
   - asks for `syslogd` to be stopped: the assessment reports it is active,
     and the apply refuses to stop it;
   - if the host has no `rsync`: edits a copied file, and expects the copy by
     tar to send that one file; refuses `delete: true`; fetches a file back.
4. Verifies the ledger and writes an evidence pack.

A pass on a real LPAR is the evidence the [plan](unix-plan.md#order-of-work)
asks for before the slice is turned on. A failure is as useful: it goes in the
postcard.

## The stand-in

```bash
./lab.sh standin up
./lab.sh check
./lab.sh standin down
```

The stand-in is an Alpine Linux container with four scripts in place of
`uname`, `oslevel`, `lssrc` and `cksum`, a Korn shell as `/bin/sh`, and no
`rsync`, `bash`, `sudo`, `sha256sum` or `openssl`. CI runs the check against
it on every pull request.

It proves that the lab script works and that ShiftMule's side of the
conversation is what the design says. **It proves nothing about AIX**, and the
check's last line says so:

```
aix check: PASS against a STAND-IN (standin ). This is not AIX and proves nothing about AIX.
```
