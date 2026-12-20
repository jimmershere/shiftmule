# Tutorial: configure a fleet of 25 Linux servers

You have 25 servers and one baseline they should all meet. This tutorial takes
you from an empty folder to a fleet that is configured, checked for drift, and
recorded, in about thirty minutes.

<video controls muted playsinline preload="metadata" poster="assets/tutorials/fleet-of-25/poster.png" width="320">
  <source src="assets/tutorials/fleet-of-25/walkthrough.mp4" type="video/mp4">
  <a href="assets/tutorials/fleet-of-25/walkthrough.mp4">Video: the whole tutorial in 40 seconds</a>
</video>

You will:

1. describe 25 servers in one inventory;
2. prove you can reach every one;
3. write a baseline as a playbook;
4. see what has drifted, without changing anything;
5. apply to one server, then a group, then the fleet;
6. catch and repair a change someone made by hand;
7. read the record of everything you did.

!!! note "Where the output on this page comes from"
    Every block of output below is real, captured on 19 December 2026 from the
    files in [`examples/tutorials/fleet-of-25/`](https://github.com/jimmershere/shiftmule/tree/main/examples/tutorials/fleet-of-25).
    It was a **rehearsal fleet**: 25 inventory entries served by one test machine,
    each confined to its own folder, as described in step 1. That is 25 real SSH
    sessions per run, but one kernel, so the timings are not what 25 separate
    machines would give. User and machine names were replaced with `deploy` and
    `rehearsal-box`.

## Before you start

| You need | Notes |
| --- | --- |
| ShiftMule on one control machine | [Quickstart](quickstart.md), step 1. Nothing is installed on the servers. |
| SSH key login to every server as one user | [SSH access](ssh-access.md). Behind a bastion, add `jump:`. |
| `sudo` without a password for that user | The baseline writes under `/etc`. [Setup guide](setup-guide.md#passwordless-sudo). |
| Debian, Ubuntu or a RHEL-family system (including Oracle Linux) on the servers | They need `sshd`, `rsync` and a shell. `rsync` is not in a RHEL-family minimal install: `dnf install rsync`. See [Supported systems](platforms.md). |

No 25 servers to hand? Rehearse on **one** spare machine first. Step 1 shows how,
and it is worth doing even if you do have the fleet.

## 1. Describe the fleet

Get the tutorial files and generate an inventory:

```bash
git clone https://github.com/jimmershere/shiftmule.git
cp -r shiftmule/examples/tutorials/fleet-of-25 ~/fleet && cd ~/fleet

./make-inventory.sh --rehearse rehearsal-box --user deploy    # practise on one machine
# or, for the real thing:
./make-inventory.sh --live example.com --user deploy          # web01.example.com … db05.example.com
```

The inventory names ten web servers, ten app servers and five databases. Each
entry carries two values of its own:

```yaml
defaults:
  user: deploy
  identity: ~/.ssh/id_ed25519
hosts:
  web01: {address: rehearsal-box, groups: [web], vars: {root: /tmp/shiftmule-rehearsal/web01, role: web}}
  web02: {address: rehearsal-box, groups: [web], vars: {root: /tmp/shiftmule-rehearsal/web02, role: web}}
  # … 23 more
```

- `role` is what the server is for. The playbook writes it to a file.
- `root` is a prefix on every path the playbook touches. In a rehearsal it is a
  scratch folder, so 25 "servers" can share one machine without colliding and
  nothing real is changed. In a live inventory it is `""`, and the same playbook
  manages the real `/etc`.

Your own servers will not be named `web01`. Edit `inventory.yml`; it is 30 lines.

```bash
shiftmule hosts
```

```text
══ inventory inventory.yml
  web01            deploy@rehearsal-box             key          control -> web01
  web02            deploy@rehearsal-box             key          control -> web02
  web03            deploy@rehearsal-box             key          control -> web03
  …
  db05             deploy@rehearsal-box             key          control -> db05
  @web             web01, web02, web03, web04, web05, web06, web07, web08, web09, web10
  @app             app01, app02, app03, app04, app05, app06, app07, app08, app09, app10
  @db              db01, db02, db03, db04, db05
```

## 2. Prove you can reach every server

```bash
shiftmule ping all --forks 8
```

```text
── web01  deploy@rehearsal-box
  · route: control -> web01
  · key: /home/ops/.ssh/id_ed25519
  · host keys: StrictHostKeyChecking=yes
  ✔ reachable; passwordless sudo: yes
…
── Summary
  25 reachable, 0 unreachable
```

Do not go on until this says `25 reachable`. For any server that is not, `ping`
prints the reason and the fix; see [Troubleshooting](troubleshooting.md).

!!! tip "Why `--forks 8` and not `--forks 25`"
    `--forks` is how many servers are worked on at once. A bastion, or one machine
    standing in for many, refuses new SSH connections once about ten are waiting
    to log in (OpenSSH's default `MaxStartups 10:30:100`). Eight stays under
    that. Against 25 separate servers with no bastion you can go higher.

## 3. Write the baseline

`baseline.yml` is seven tasks. Six are [resources](resources.md): they describe a
state, and ShiftMule changes a server only where it differs. One is an action.

```yaml
name: baseline
description: Fleet baseline — shared files, role marker, SSH hardening.
hosts: all
tasks:
  - name: fleet config directory
    file: {path: "{{ host.root }}/etc/fleet", state: directory, mode: "0755"}
    become: true

  - name: ssh drop-in directory
    file: {path: "{{ host.root }}/etc/ssh/sshd_config.d", state: directory, mode: "0755"}
    become: true

  - name: shared files (banner and fleet settings)
    sync: {src: files/, dest: "{{ host.root }}/etc/fleet/shared/"}
    become: true

  - name: role marker
    line:
      path: "{{ host.root }}/etc/fleet/role"
      regexp: "^role="
      line: "role={{ host.role }}"
      create: true
    become: true

  - name: no root login over SSH
    line:
      path: "{{ host.root }}/etc/ssh/sshd_config.d/60-fleet.conf"
      regexp: "^#?[[:space:]]*PermitRootLogin[[:space:]]"
      line: "PermitRootLogin no"
      create: true
    become: true
    controls: ["NIST_SP_800_53:AC-17"]

  - name: no password login over SSH
    line:
      path: "{{ host.root }}/etc/ssh/sshd_config.d/60-fleet.conf"
      regexp: "^#?[[:space:]]*PasswordAuthentication[[:space:]]"
      line: "PasswordAuthentication no"
    become: true
    controls: ["NIST_SP_800_53:IA-2"]

  - name: ssh drop-in is root's, and only root's to write
    file: {path: "{{ host.root }}/etc/ssh/sshd_config.d/60-fleet.conf", owner: root, group: root, mode: "0644"}
    become: true
```

What to notice:

- `{{ host.role }}` gives each server its own value from the inventory. One
  playbook, 25 different results.
- `controls:` labels a task with the control it supports. The label is stored in
  the run record, so an assessment can be filed as evidence.
- `sync` copies the `files/` folder. It is an action, so it has no "compliant"
  state to assess; rsync itself decides what to send.

Check it, then read the plan for one server. Neither command connects to anything.

```bash
shiftmule lint baseline.yml
shiftmule run  baseline.yml --limit web01
```

```text
══ lint baseline.yml
  ✔ baseline: 1 host entry, 7 task(s), OK

══ shiftmule dry run — baseline
  · Fleet baseline — shared files, role marker, SSH hardening.

══ web01  deploy@rehearsal-box
── fleet config directory
  [dry-run] file: ensure /tmp/shiftmule-rehearsal/web01/etc/fleet: directory, mode 0755
  [dry-run]   reads the current state first; changes (sudo) only what differs. See it without changing anything: --assess
…
── Summary
  · web01            planned     would run=7 skipped=0
  DRY RUN — no host was contacted. Re-run with --apply to execute.
```

## 4. See what has drifted

`--assess` logs in to every server, reads, and changes nothing.

```bash
shiftmule run baseline.yml --assess --forks 8
```

```text
══ web01  deploy@rehearsal-box
── fleet config directory
  ▲ file: /tmp/shiftmule-rehearsal/web01/etc/fleet: directory, mode 0755 — DRIFT: /tmp/shiftmule-rehearsal/web01/etc/fleet does not exist
  ~ shared files (banner and fleet settings) (sync is an action, not a resource: not assessed)
── no root login over SSH  [NIST_SP_800_53:AC-17]
  ▲ line: …/etc/ssh/sshd_config.d/60-fleet.conf: has line 'PermitRootLogin no' — DRIFT: …/60-fleet.conf does not exist
…
── Summary
  ▲ web01            drift       compliant=0 drift=6 not-assessed=1 skipped=0 failed=0
  ▲ web02            drift       compliant=0 drift=6 not-assessed=1 skipped=0 failed=0
  … (all 25)
  ASSESSMENT — hosts were read, nothing was changed.
```

Nothing has been applied yet, so everything is drift. The exit code is `3`, which
is how a timer or CI job knows to alert. `0` means compliant, `1` means a server
failed or could not be reached.

## 5. Apply: one server, one group, the fleet

Start with a single canary and read every line of its output.

```bash
shiftmule run baseline.yml --apply --limit web01
```

```text
── fleet config directory
  · file: …/web01/etc/fleet: directory, mode 0755 — was: …/web01/etc/fleet does not exist
  ✔ file: …/web01/etc/fleet: directory, mode 0755 (changed)
── shared files (banner and fleet settings)
  ✔ synced files/ -> web01:…/web01/etc/fleet/shared/ (4 item(s) changed)
── role marker
  ✔ line: …/web01/etc/fleet/role: has line 'role=web' (changed)
…
── Summary
  ✔ web01            changed     changed=6 ran=0 ok=1 skipped=0 ignored=0 failed=0
  run record: .shiftmule/runs/20261219T092648Z-run/run.json (chained into the audit ledger)
```

Each resource prints what it found (`was:`) and what it did. Then widen the run:
a group, then everyone.

```bash
shiftmule run baseline.yml --apply --limit web --forks 5
shiftmule run baseline.yml --apply --forks 8
```

```text
── Summary
  ✔ web01            ok          changed=0 ran=0 ok=7 skipped=0 ignored=0 failed=0
  ✔ web02            ok          changed=0 ran=0 ok=7 skipped=0 ignored=0 failed=0
  …
  ✔ app01            changed     changed=6 ran=0 ok=1 skipped=0 ignored=0 failed=0
  ✔ app02            changed     changed=6 ran=0 ok=1 skipped=0 ignored=0 failed=0
  …
  ✔ db05             changed     changed=6 ran=0 ok=1 skipped=0 ignored=0 failed=0
```

The web servers were already done, so the fleet-wide run left them alone and
changed the other fifteen. The run over all 25 took 15 seconds on the rehearsal
fleet. With more than one server at a time, each server's output is printed as a
block when it finishes, so the log stays readable.

If a task fails, that server stops and the others carry on. The run exits
non-zero and the summary names the server.

Now prove it. Assess again, then apply again.

```bash
shiftmule run baseline.yml --assess --forks 8    # exit 0
shiftmule run baseline.yml --apply  --forks 8
```

```text
  ✔ db05             compliant   compliant=6 drift=0 not-assessed=1 skipped=0 failed=0
  ASSESSMENT — hosts were read, nothing was changed.

  ✔ web01            ok          changed=0 ran=0 ok=7 skipped=0 ignored=0 failed=0
  ✔ web02            ok          changed=0 ran=0 ok=7 skipped=0 ignored=0 failed=0
```

`changed=0` on a second apply is the test of a good baseline: run it as often as
you like and nothing moves unless something drifted.

!!! warning "What the rehearsal caught"
    The first draft of this playbook failed that test. It synced the shared files
    straight into `/etc/fleet`, then set modes on that folder and on one of the
    files with `file` tasks. Every run reported three changes, on every server,
    forever: rsync copies the modes it finds in `files/`, the `file` tasks put
    them back, and the next run's rsync undid that again.

    The fix is in the playbook above. The shared files get a folder of their own,
    `/etc/fleet/shared/`, and no other task sets a mode inside it. The general
    rule: **let one task own each path.** This is the kind of mistake a rehearsal
    is for. On the scratch folders it cost a re-run.

## 6. Catch a change made by hand

Someone logs in to `web03` and re-enables root login "just for a minute".
Someone else loosens a file mode on `db02`. In the rehearsal, with `exec`:

```bash
shiftmule exec web03 --apply --become -- "sed -i 's/^PermitRootLogin no/PermitRootLogin yes/' {{ host.root }}/etc/ssh/sshd_config.d/60-fleet.conf"
shiftmule exec db02  --apply --become -- "chmod 0666 {{ host.root }}/etc/ssh/sshd_config.d/60-fleet.conf"
```

The next assessment finds exactly those two.

```bash
shiftmule run baseline.yml --assess --forks 8    # exit 3
```

```text
══ web03  deploy@rehearsal-box
── no root login over SSH  [NIST_SP_800_53:AC-17]
  ▲ line: …/web03/etc/ssh/sshd_config.d/60-fleet.conf: has line 'PermitRootLogin no' — DRIFT: the line is not in …/60-fleet.conf (1 other line(s) match the pattern)

══ db02  deploy@rehearsal-box
── ssh drop-in is root's, and only root's to write
  ▲ file: …/db02/etc/ssh/sshd_config.d/60-fleet.conf: owner root, group root, mode 0644 — DRIFT: mode is 666, want 644

── Summary
  ▲ web03            drift       compliant=5 drift=1 not-assessed=1 skipped=0 failed=0
  ▲ db02             drift       compliant=5 drift=1 not-assessed=1 skipped=0 failed=0
  … (23 others compliant)
```

Applying repairs those two tasks on those two servers and touches nothing else.

```bash
shiftmule run baseline.yml --apply --forks 8
```

```text
  ✔ line: …/web03/etc/ssh/sshd_config.d/60-fleet.conf: has line 'PermitRootLogin no' (changed)
  ✔ file: …/db02/etc/ssh/sshd_config.d/60-fleet.conf: owner root, group root, mode 0644 (changed)
  ✔ web03            changed     changed=1 ran=0 ok=6 skipped=0 ignored=0 failed=0
  ✔ db02             changed     changed=1 ran=0 ok=6 skipped=0 ignored=0 failed=0
```

To find drift without waiting for someone to look, schedule the assessment and
alert on a non-zero exit. See [Scheduling](scheduling.md):

```bash
shiftmule schedule add nightly-baseline \
  --command "shiftmule run baseline.yml --assess --forks 8 --quiet" --on-calendar "*-*-* 03:00:00"
```

## 7. Read the record

Every assessment and every applied run was written down.

```bash
shiftmule history --limit 4
shiftmule audit verify
```

```text
[PASS] 20261219T092808Z-run (dry run)
  Hosts: web01, web02, web03, … db05

[PASS] 20261219T092758Z-run
  Hosts: web01, web02, web03, … db05

[FAIL] 20261219T092750Z-run (dry run)
  Hosts: web01, web02, web03, … db05

[ok] audit ledger intact: 9 entr(y/ies), chain + Merkle consistent
     merkle_root=9666e4dbb9bcb5712b997ffc5da6cd81edb4a136dcb3535ef13c27d2af1c87ec
```

Reading from the bottom: the assessment that found the two drifted servers
(`history` labels assessments `dry run`, and one that finds drift `FAIL`), the
apply that repaired them, and the final clean assessment. `audit verify`
recomputes the hash chain over all nine runs, so an edited or deleted record
would show. Records hold task names, statuses and control tags, never file
contents. More in [Audit ledger](audit-ledger.md).

## Going live

The rehearsal and the real run use the same `baseline.yml`. What changes is the
inventory: `./make-inventory.sh --live example.com` sets each `root` to `""` and
each `address` to a real server.

Before the first live `--apply`:

- [ ] `shiftmule ping all` reports 25 reachable, with `passwordless sudo: yes`.
- [ ] You have read a dry run and an `--assess` against the live inventory.
- [ ] **You are logged in by key, not password, and you have a second session
      open on the canary.** This baseline turns off SSH password login. `ping`
      succeeding proves the key works, but keep the spare session until you have
      logged in afresh after the change.
- [ ] You apply to one server first (`--limit`), then one group, then all.

Two things the rehearsal could not exercise, because they act on the machine as
a whole and not on a folder:

1. **sshd does not read the drop-in until it reloads.** Add a task that checks
   the configuration and reloads, and run it deliberately:

    ```yaml
      - name: reload sshd
        shell: "sshd -t && systemctl reload ssh || systemctl reload sshd"
        become: true
    ```

    ShiftMule has no handlers, so this task runs on every apply. Reloading is
    harmless when nothing changed; if you would rather it did not, keep it in a
    second playbook and run that after a baseline run reports `changed`.

2. **Packages, services, kernel settings and accounts.** These have their own
   resource types (`package`, `service`, `sysctl`, `user`), described in
   [Resources](resources.md). They were not run for this tutorial. Add them one
   at a time, assess, and apply to a canary first. A fuller starting point, with
   22 tasks, is `examples/baselines/linux-cm6-starter.yml`.

Servers behind a bastion need one line in the inventory, and short-lived
certificates are three commands; both are in [SSH access](ssh-access.md).

## What to remember

| Do this | Because |
| --- | --- |
| Dry run, then `--assess`, then `--apply` | Each step shows you more before anything changes. |
| One server, one group, the fleet | A mistake costs one server. |
| Apply twice; expect `changed=0` | It proves the baseline is stable. |
| Let one task own each path | Two tasks that disagree will flip a setting forever. |
| Rehearse with `root:` on a spare machine | It found a real bug in this tutorial's own first draft. |
| Schedule `--assess` and alert on exit `3` | Drift is found the night it happens. |
