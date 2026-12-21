# sunos lab

Real SunOS kernels under QEMU, for ShiftMule's Solaris 11.4 and illumos
support: OmniOS, and Oracle Solaris 11.4 with a global and a non-global zone.

```bash
LAB_SOLARIS=accept ./lab.sh up     # OmniOS + Solaris 11.4 + zone z1
eval "$(./lab.sh env)"
shiftmule yard census
./lab.sh check                     # the whole walkthrough, with assertions
./lab.sh down
```

`./lab.sh up` without `LAB_SOLARIS=accept` starts OmniOS alone. Solaris is
Oracle's software under Oracle's licence (the CBE release: free for
development and testing, not production); the lab downloads it only when you
set that variable, or uses your own image with `LAB_SOLARIS_IMAGE`.

The walkthrough, what the lab proves and what it does not:
[docs/lab-sunos.md](../../docs/lab-sunos.md).

| File | What it is |
| --- | --- |
| `lab.sh` | Boots the machines, makes the `mule` login, pins host keys, runs the check |
| `baseline.yml` | `file`, `sync`, `line`, an IPS `package`, an SMF `service` |
| `refused.yml` | A Linux playbook, to be refused by name |
| `rsync-absent.yml`, `rsync-present.yml` | Take `rsync` off a host with IPS, and put it back |
| `mirror.yml` | `delete: true`, which the tar copy refuses |
| `fetch.yml` | One file back from each host |
| `files/` | What the baseline copies. `notes.bak` is excluded; `current.conf` is a symbolic link |
