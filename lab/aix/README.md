# aix lab

**ShiftMule has never run on AIX.** This lab is ready for the day an AIX 7.2
or 7.3 LPAR is on the bench. It adopts a system you can already ssh to, needs
no root, and writes only under `~/shiftmule-lab` there.

```bash
./lab.sh adopt aix01 my-lpar    # a Host from your ~/.ssh/config
./lab.sh postcard               # the answers to publish, failures included
./lab.sh check
./lab.sh clean
```

Without an LPAR, `./lab.sh standin up` starts a container that answers like
AIX so the lab script itself can be run. It is Alpine Linux. It proves nothing
about AIX.

The walkthrough and what it does to your system:
[docs/lab-aix.md](../../docs/lab-aix.md).

| File | What it is |
| --- | --- |
| `lab.sh` | adopt, postcard, check, clean, and the stand-in |
| `baseline.yml` | a directory, a copy, one line, and `sshd` read through SRC. No root |
| `refused.yml` | a package, a group and `enabled: true`: no AIX form |
| `src-stopped.yml` | asks for `syslogd` stopped; assessed, never acted on |
| `mirror.yml`, `fetch.yml` | `delete: true` refused by the tar copy; one file back |
| `Containerfile.standin`, `standin/` | the stand-in. Not AIX |
