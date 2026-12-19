# ShiftMule

<img src="assets/shiftmule-hero.png" alt="ShiftMule. Agentless deployment and runbooks for Linux fleets. Check the plan. Run the job. Leave a record. With Grady, the runbook mule." width="840">

ShiftMule runs your work on other machines over plain SSH and rsync, with nothing
installed on them. Describe your hosts once, write a playbook you can read top to
bottom, see exactly what a run would do before it does anything, and keep a
tamper-evident record afterwards.

[See it run](tour.md){ .md-button .md-button--primary }
[Quickstart](quickstart.md){ .md-button }
[Source on GitHub](https://github.com/jimmershere/shiftmule){ .md-button }

## The whole loop

```bash
shiftmule start --hosts web1.example.com,web2.example.com --user deploy
shiftmule ping all                           # can I reach them, and if not, why?
shiftmule run playbooks/hello.yml            # dry run: prints every command
shiftmule run playbooks/hello.yml --apply    # do it
```

<video controls muted playsinline preload="metadata" poster="assets/tour/run.png" width="840">
  <source src="assets/tour/run.mp4" type="video/mp4">
  <a href="assets/tour/run.mp4">Video: lint, dry run, then apply (16 seconds)</a>
</video>

More clips and screenshots: [See it run](tour.md).

## Why people pick it

- **Nothing on your hosts.** Targets need `sshd`, `rsync` and a shell. There is no agent and no daemon.
- **Dry run is the default.** Every command prints what it would do. `--apply` executes.
- **Failures explain themselves.** `ping` tells you why a host is unreachable and what to do about it.
- **Every applied run is recorded.** Runs are hash-chained into an audit ledger that `audit verify` can check.
- **Baselines you can assess.** Resource tasks describe a state; `--assess` reports compliant or drifted without changing anything, tagged to NIST 800-53 and CMS ARS controls.
- **One runtime dependency** (PyYAML). A single-file build exists for air-gapped networks.

Not sure it fits? [When to use ShiftMule](when-to-use-shiftmule.md) says where it
does not, and compares it with Ansible.

## Install

Needs Python 3.12+, `ssh` and `rsync` on the machine you run it from.

```bash
git clone https://github.com/jimmershere/shiftmule.git && cd shiftmule
python3 -m venv .venv && .venv/bin/pip install -e .
ln -s "$PWD/.venv/bin/shiftmule" ~/.local/bin/shiftmule
shiftmule --help
```

Then follow the [Quickstart](quickstart.md).

## Start here
- [See it run](tour.md) — short videos and screenshots of setup and a first run
- [Learn ShiftMule in ten minutes](learn.md)
- [Quickstart](quickstart.md)
- [Tutorial: configure a fleet of 25 Linux servers](tutorial-fleet-of-25.md)
- [Setup guide](setup-guide.md)
- [Troubleshooting](troubleshooting.md)
- [When to use ShiftMule](when-to-use-shiftmule.md)

## Orchestrate hosts
- [Playbooks](playbooks.md) — task types, expressions, run records
- [Resources](resources.md) — state-describing tasks, `--assess`, control tags, a starter baseline
- [SSH access](ssh-access.md) — inventory, keys, jump servers, certificates
- [Scheduling & triggers](scheduling.md)

## Deploy files
- [First deploy walkthrough](first-deploy-walkthrough.md)
- [Guided setup](guided-setup.md)
- [Plan schema (v2)](plan-schema.md) · [Config schema](config-schema.md)
- [Desired-state convergence](desired-state.md)
- [Fleet execution](fleet.md) — rolling batches, failure thresholds
- [Connectors](connectors.md) · [Hooks](hooks.md) · [Profiles](profiles.md)
- [Rollback & run GC](rollback.md)

## Prove and protect
- [Audit ledger](audit-ledger.md)
- [Secrets](secrets.md)
- [Command execution safety](command-execution-safety.md)

## Reference
- [Command reference](commands.md) — every command, option, exit code, environment variable
- [Web UI: Semaphore & n8n](ui-semaphore-n8n.md)

## Help build it
ShiftMule is MIT licensed and looking for contributors. [Contribute](contributing.md)
covers the developer setup, the code map and how to propose a change.

ShiftMule was called Local-81 until December 2026; the `local81` command still works.

<p align="center">
  <img src="assets/shiftmule-slogan.png" alt="Don't be an @$$. ShiftMule it." width="560">
</p>
