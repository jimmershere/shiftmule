<p align="center">
  <img src="docs/assets/shiftmule-hero.png" alt="ShiftMule. Agentless deployment and runbooks for Linux fleets. Check the plan. Run the job. Leave a record. Beside the wordmark stands Grady, a steady-eyed mule in a hi-vis orange vest holding a navy runbook." width="840">
</p>

<p align="center">
  <a href="https://github.com/jimmershere/shiftmule/actions/workflows/ci.yml"><img src="https://github.com/jimmershere/shiftmule/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue.svg" alt="Python"></a>
</p>

<p align="center">
  <b><a href="https://jimmershere.github.io/shiftmule/">Documentation</a></b> ·
  <a href="https://jimmershere.github.io/shiftmule/tour.html">See it run</a> ·
  <a href="https://jimmershere.github.io/shiftmule/quickstart.html">Quickstart</a> ·
  <a href="https://jimmershere.github.io/shiftmule/contributing.html">Contribute</a>
</p>

ShiftMule runs your work on other machines over plain **SSH + rsync**, with **no agent or daemon on your hosts**. Describe your hosts once, write a playbook you can read top to bottom, and see exactly what a run would do before it does anything. Every applied run is recorded in a tamper-evident audit ledger.

## Ten-minute start

```bash
shiftmule start --hosts web1.example.com,web2.example.com --user deploy
shiftmule ping all                           # can I reach them — and if not, why?
shiftmule run playbooks/hello.yml            # dry run: prints every command
shiftmule run playbooks/hello.yml --apply    # do it
```

That is the whole loop. **[docs/learn.md](docs/learn.md)** walks through it and
includes a cheat sheet and an Ansible-to-ShiftMule mapping.

## A playbook

```yaml
name: web-release
hosts: web
vars: {release: "2026.12"}
tasks:
  - name: push the build
    sync: {src: ./dist/, dest: "/srv/app/{{ release }}"}
  - name: confirm
    pause: {prompt: "Restart app on {{ host.name }}?"}
  - name: restart
    shell: systemctl restart app
    become: true
```

```bash
shiftmule lint playbooks/web-release.yml
shiftmule run  playbooks/web-release.yml --apply --limit web1    # one host first
shiftmule run  playbooks/web-release.yml --apply --forks 5       # then the rest
shiftmule exec web --apply -- uptime                             # one-off command
```

## Reaching your hosts

| Setup | Inventory | Commands |
| --- | --- | --- |
| A key | `identity: ~/.ssh/id_ed25519` | `shiftmule keys ensure --execute`, `shiftmule keys copy --hosts … --execute` |
| Through a jump server | `jump: bastion` | none — your key never leaves the control node |
| Short-lived certificates | `certificate: ~/.ssh/id_ed25519-cert.pub` | `shiftmule ca init`, `ca trust all`, `ca sign` (each with `--execute`) |

Details: **[docs/ssh-access.md](docs/ssh-access.md)**.

## What's inside

- **Playbooks and ad-hoc commands** — `run`, `lint`, `hosts`, `exec`, `ping`, `start`: six actions and a strict `{{ expression }}` language. Dry run is the default; `--apply` executes.
- **Resources and baselines** — `file`, `line`, `sysctl`, `service`, `package`, `user`, `group`, `mount` describe a state; ShiftMule changes only what differs. `run --assess` connects read-only and reports compliant or drifted, with NIST 800-53 / CMS ARS control tags in the run record. See [docs/resources.md](docs/resources.md).
- **Inventory, jump servers, certificates** — hosts and groups named once; `jump:` for bastions; `shiftmule ca` for an SSH certificate authority.
- **Desired-state deploy and repair** — `plan`, `deploy`, `rollback`; `deploy --check` detects drift and a converge run repairs only what moved, content-addressed by sha256.
- **Tamper-evident audit ledger** — every applied run is hash-chained and Merkle-rooted. `audit verify` recomputes the chain, `audit prove` gives an inclusion proof, `audit emit` POSTs a signed receipt.
- **Yard** — know which hosts can take a playbook before the change window opens. `yard census` asks each host what it is with one POSIX script and writes nothing on it; a playbook's `needs:` skips and names any host missing a command; `--change CHG-10482` stamps the run; `audit pack` writes one HTML evidence pack for the auditor. See [docs/yard.md](docs/yard.md).
- **Secrets never at rest** — config holds *references* (`env://`, `bao://`, `sops://`, `delinea://`), never literals; run records never contain task output.
- **Web UI and automation** — render a [Semaphore](https://semaphoreui.com) front end or n8n workflows. The CLI stays the engine.
- **Compliance and databases** — read-only NIST/CMS-mapped checks with advisory hardening plans, and safe `db doctor`/`backup`/`audit` for PostgreSQL 17, Oracle 19c and SQLite.

## Two ways to work

| Use a **playbook** (`shiftmule run`) when… | Use a **plan** (`shiftmule plan` / `deploy`) when… |
| --- | --- |
| the work is a sequence of steps: sync, command, check, report | the work is "make these files match" |
| you want it readable as a runbook | you want drift detection, convergence and `rollback` |
| it mixes local and remote steps | you want rolling batches with a failure threshold |

Most people start with playbooks. The plan-based path starts at
[docs/first-deploy-walkthrough.md](docs/first-deploy-walkthrough.md).

## Install

Requires Python 3.12+, `ssh` and `rsync` on the control node (plan-based deploys
also use `bash`, `find` and `sha256sum`). Targets need `sshd`, `rsync` and a shell.
Tested on the Debian family and the RHEL family, including Oracle Linux 8 and 9,
with limited support for Oracle Solaris 11.4 and illumos (SMF, IPS, no rsync needed):
[docs/platforms.md](docs/platforms.md).

```bash
git clone https://github.com/jimmershere/shiftmule.git && cd shiftmule
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/shiftmule --help
```

Put it on your `PATH` with `ln -s "$PWD/.venv/bin/shiftmule" ~/.local/bin/shiftmule`.
Debian/RPM packages and a pip-free zipapp for air-gapped networks are under
`packaging/` (see below).

## Documentation

| Read | For |
| --- | --- |
| [docs/learn.md](docs/learn.md) | The ten-minute introduction and cheat sheet |
| [docs/tutorial-fleet-of-25.md](docs/tutorial-fleet-of-25.md) | A worked tutorial: one baseline on 25 servers, with drift detection |
| [docs/playbooks.md](docs/playbooks.md) | Task types, attributes, expressions, run records |
| [docs/ssh-access.md](docs/ssh-access.md) | Inventory, keys, jump servers, certificates |
| [docs/commands.md](docs/commands.md) | Every command, option, exit code and environment variable |
| [docs/troubleshooting.md](docs/troubleshooting.md) | When something does not work |
| [docs/index.md](docs/index.md) | Everything else: plans, fleet deploys, secrets, scheduling, audit, UI |

## See it run — the BAR Exam

A live, run-it-on-your-own-hardware stress test: ShiftMule manages **10 heterogeneous Linux endpoints** — onboard them, deploy a release to all ten, break two on purpose, converge them back, and prove every run with the audit ledger.

**▶ Live demo & captured run — [portwright.io/local81](https://portwright.io/local81)** (recorded under the tool's former name, Local-81)

Every panel on that page is real captured output (5–10s clips): deploy to ten hosts over SSH+rsync, drift detection & repair, and `audit verify` / `prove` / `emit`.

## Meet Grady

<p align="center">
  <img src="docs/assets/shiftmule-slogan.png" alt="Don't be an @$$. ShiftMule it." width="620">
</p>

Grady is the mule on the cover: hi-vis vest, name tag, runbook under one arm, and
the expression of someone who has read the plan and expects you to as well. He is
the tool's whole attitude in one animal:

- **Check the plan.** Every command is a dry run until you say otherwise.
- **Run the job.** Plain SSH and rsync, one host or five hundred, nothing installed on them.
- **Leave a record.** Every applied run is written down and hash-chained.

Mules are not fast or clever. They are sure-footed, they carry the load, and they
do not do anything they have not been convinced is safe. That is the brief.

## Formerly Local-81

ShiftMule was called **Local-81** until December 2026, after the bakery local at
the Chef Pierre plant in Traverse City, Michigan. The commands are the same. The
old `local81` command still works and tells you the new name, existing
`.local81/` project directories are used in place, and `LOCAL81_*` environment
variables are still read. See [CHANGELOG.md](CHANGELOG.md).

## Verify a fresh clone

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e .[dev]
make test
make python-test
make quality
```

`make test` runs Python compile checks and the baseline shell regression suite. `make python-test` runs the pytest suite. `make quality` runs compile, lint, format, pytest and repository security gates. See `CONTRIBUTING.md`.

## Install package builds

Debian/Ubuntu and RHEL-style package scaffolds live under `packaging/`.

See:
- `packaging/deb/README.md`
- `packaging/deb/build-deb.sh`
- `packaging/rpm/README.md`
- `packaging/rpm/shiftmule.spec`
- `packaging/rpm/build-rpm.sh`

Both package formats install ShiftMule as an application bundle under `/opt/shiftmule`,
expose `/usr/bin/shiftmule`, ship `/etc/shiftmule/shiftmule.ini.example`, and require a
Python 3.12 runtime on the target system.
