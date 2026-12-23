# Changelog

All notable changes to ShiftMule are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Limited support for Oracle Solaris 11.4 and illumos (OmniOS), x86_64**
  (`docs/unix-plan.md`, `docs/lab-sunos.md`). A first slice, run against real
  kernels on every change: a Solaris 11.4.90 global zone, a non-global zone,
  and OmniOS r151060.
  - **What works**: `yard census`, `shell`, `sync`, `fetch`, `file`, `line`,
    `service` and `package`, with `--assess`, drift and repair.
  - **`service` speaks SMF.** The name must be an FMRI with a colon matching
    one instance. `enabled` is `svcadm enable` / `disable` (persistent, and it
    starts or stops the service); `state` alone is a temporary change (`-t`);
    the two must agree when both are given. A service in maintenance is
    reported, never cleared. `svc:/network/ssh:default` cannot be stopped.
  - **`package` speaks IPS**, with `--deny-new-be`: `pkg` is never allowed to
    create a boot environment, and no licence is accepted for the operator. It
    waits up to a minute when another `pkg` client holds the image (a global
    zone and its zones take turns).
  - **`file` and `line` use POSIX tools only** off Linux (`ls -ld`, XPG4
    `awk`, `cp -p`): no GNU `stat`, no `chmod --reference`.
  - **Copy without rsync** (`src/shiftmule/playbook/tarcopy.py`): when the
    census shows a Solaris or illumos host has no `rsync`, `sync` compares
    SHA-256 on both sides (`digest` on the host), sends only what differs as a
    ustar stream into `tar xpof -`, and checks again. `exclude` means what it
    means for rsync, because the control node's `rsync --dry-run` makes the
    list. It never deletes: `delete: true` is refused. `fetch` brings one
    regular file back through `cat`, written owner-only (`0600`).
  - **Pre-flight platform check** (`src/shiftmule/yard/preflight.py`): `run`
    reads each host's census postcard and names every task that has no form
    there (`sysctl`, `mount`, `user`, `group`; a systemd unit name on an SMF
    host; an FMRI or an IPS name on a Linux host; `delete: true` where the copy
    would go by tar). Such a host is skipped like a contract refusal. A host
    with no postcard is driven exactly as before, and a task behind a `when:`
    is left to the run.
  - **`lab/sunos`**: boots OmniOS and Solaris 11.4 under QEMU/KVM, installs a
    non-global zone, and `./lab.sh check` runs the whole walkthrough with
    assertions. Solaris is downloaded only with `LAB_SOLARIS=accept`. CI runs
    the check against Solaris 11.4 and OmniOS.
  - New tier `limited` and verb status `refused` in `shiftmule yard platforms`.
    illumos is told apart from Oracle Solaris (`family: illumos`).
- **Yard** (`docs/yard.md`): four optional pieces that tell you which hosts can
  take a playbook before anything is touched. A playbook with no `needs:` and a
  project with no `policy:` behave exactly as before.
  - **`shiftmule yard census`**: one POSIX `sh` script per host
    (`src/shiftmule/yard/census.sh`), nothing written on the host. Postcards go
    to `.shiftmule/census/census-<UTC>.jsonl` with a CSV beside it. Reports OS
    id and version, kernel (an Oracle UEK string is kept), init, package tool,
    checksum tool, service tool, SELinux mode, zone, LPAR, clock skew, free
    disk and CPU count.
  - **`needs:`** playbook key and **`shiftmule yard contract`**: a matrix of
    hosts against commands, checked with `command -v`. `run --apply` skips a
    host that lacks one, says which, and runs the others. A dry run prints the
    matrix from census postcards and still opens no socket.
    `--strict-contract` exits `4` if any host was skipped.
  - **Change stamp**: `run --change ID` and `exec --change ID` put a change id
    on the run record and ledger event. `policy.require_change` (off by
    default; project config or profile) refuses `--apply` without one before
    any host is contacted. `policy.change_pattern` constrains the id.
  - **`shiftmule audit pack --change ID`**: one self-contained HTML evidence
    pack built from the verified ledger: playbooks, task names, hosts applied,
    hosts skipped and why, Merkle root, an inclusion proof per entry. No
    command output.
- **Tutorial: configure a fleet of 25 Linux servers** (`docs/tutorial-fleet-of-25.md`,
  files in `examples/tutorials/fleet-of-25/`): inventory generator with a
  rehearsal mode (25 entries on one machine, each in its own folder), a
  seven-task baseline, assess / canary / fleet apply, drift and repair, and the
  run record. All output on the page was captured from real runs.
- **Resource task types**: `file`, `line`, `sysctl`, `service`, `user`, `group`
  and `mount` describe a state; ShiftMule reads the host, changes only what
  differs and reads again to confirm (`src/shiftmule/playbook/resources.py`,
  `docs/resources.md`).
- **`shiftmule run --assess`**: connects read-only and reports each resource as
  compliant or drifted. Changes nothing, writes a run record, exits `3` on drift.
- **`controls:`** task attribute: `FRAMEWORK:ID` tags (NIST SP 800-53, CMS ARS,
  CIS) shown in output and stored in the run record.
- `examples/baselines/linux-cm6-starter.yml`: the Linux settings the compliance
  scanner checks, as 22 assessable, enforceable tasks.

- **Oracle Linux 8 and 9** are tested, as RHEL-family hosts and as a control
  node (`docs/platforms.md`). CI runs the test suite inside the official
  `oraclelinux:8` and `oraclelinux:9` images and runs a playbook over real SSH
  against both. No Oracle-specific code was needed. Not covered, and not
  claimed: the Unbreakable Enterprise Kernel and SELinux in enforcing mode.
- **yard6 lab** (`lab/yard6/`, `docs/lab-yard6.md`): six containers with their
  own `sshd` — Oracle Linux 8 and 9, Rocky Linux 9, Ubuntu 24.04, Debian 12 and
  Alpine 3.20 — for trying census, contract, the change gate, drift and the
  evidence pack. `./lab.sh check` runs the whole walkthrough with assertions;
  CI runs it on every pull request and keeps the census and the pack.

- **Solaris 11.4 and AIX 7.2 / 7.3: census only, plus a framework**
  (`docs/unix-plan.md`). Not support. Nothing here has run on a real Solaris
  or AIX machine.
  - `shiftmule yard platforms` prints the tiers — `supported`, `census-only`,
    `untested` — and where the census put each host. Postcards and the census
    CSV carry a `tier`.
  - `src/shiftmule/yard/platforms.py` and `ladders.py`: the checksum ladder
    (`sha256sum`, `sha256`, `digest`, `cksum -h SHA256` on AIX 7.2 TL2+,
    `openssl`), the copy ladder (`rsync`, else `tar` over ssh) and the
    service-name rule, as selection and command builders tested against stub
    tools. **None of it is wired into a task**, and a test fails if that
    changes without the docs.
  - `run --apply` warns when a playbook without `needs:` targets a host the
    census put in `census-only`. It does not stop the run.

- **AIX 7.2 / 7.3: the first slice is written, and off** (`docs/unix-plan.md`,
  `docs/lab-aix.md`). AIX stays `census-only` and no verb is claimed: nothing
  here has run on a real AIX system.
  - Behind `SHIFTMULE_AIX_PREVIEW=1` on the control node: `file` and `line` by
    the POSIX path, `sync` by tar compared with `cksum -h SHA256` (tried on the
    host, else `openssl`), `fetch` through `cat`, and `service` reading SRC
    subsystems with `lssrc`. A run that connects with the switch on says so for
    every AIX host.
  - SRC is read only: `--assess` reports a difference, `--apply` refuses to act
    on one. `startsrc`, `stopsrc` and `installp` are never run. `enabled` has
    no AIX form and is refused.
  - **`lab/aix`**: adopts an AIX system you can already reach over ssh, needs
    no root, writes only under `~/shiftmule-lab`, and `./lab.sh postcard` keeps
    the answer to every question the plan needs an LPAR for. A stand-in
    container (Alpine answering like AIX, Korn shell as `/bin/sh`) lets CI run
    the lab script itself; it proves nothing about AIX and says so.

### Changed
- **AIX hosts are refused by name instead of failing in the middle.** With a
  census postcard, `run` skips an AIX host for every task except `shell`, and
  for a copy to a host with no `rsync`. Without one, each resource task
  refuses on the host at its first line. Before, such a run went ahead with a
  warning and failed at the first GNU tool it could not find.
- `shiftmule exec` reads census postcards as `run` does: a host whose census
  shows no bash gets the command through `/bin/sh`.
- Census: on AIX `arch` is `uname -p` (`powerpc`); `uname -m` there is a
  machine id.
- **Census** (`census.sh`): on a SunOS kernel `arch` is `isainfo -n` (`amd64`,
  not the `i86pc` that `uname -m` prints), `nproc` falls back to `psrinfo`
  (Solaris 11.4 has no `getconf NPROCESSORS_ONLN`), `checksum_tool` prefers the
  core `digest` over the optional `sha256sum`, and a host with no
  `/etc/os-release` reports `uname -v` as its release. New key `os_build`
  (`BUILD_ID` from os-release; on Solaris the update level). Linux postcards
  gain an empty or distribution-supplied `os_build` and are otherwise unchanged.
- **Solaris 11.4 moved from `census-only` to `limited`**; AIX stays
  `census-only`. The warning `run --apply` prints for a census-only host now
  fires for AIX alone. The checksum ladder asks `digest` first on SunOS.
- `shell` and every resource run under `sh -c` instead of `bash -c` on a host
  whose fresh census postcard says it has no bash. Hosts with bash, and hosts
  with no postcard, are unchanged.
- Lint accepts an SMF FMRI as a `service` name and an IPS name (with a slash)
  as a `package` name. A name of the wrong kind for a host is refused when the
  host's kind is known, and by the task itself on the host otherwise.
- Playbook ledger events gain `change`, `needs`, `applied`, `skipped` and
  `failed` when a run uses `--change` or `needs:`; events from runs that use
  neither are unchanged. No new schema file.
- `shiftmule audit` subcommands read the ledger from the same place run records
  are written, so they also find it outside a project
  (`$XDG_STATE_HOME/shiftmule/`). Inside a project nothing changes.
- New exit code `4` for playbook commands: the contract skipped every host, or
  any host under `--strict-contract`.

### Fixed
- A dry run, or an `--assess` without `--change`, no longer reads the change
  policy at all. A malformed `policy:` block or a mistyped `--profile` used to
  stop those too; now it only stops what it is meant to stop, an apply.
- The census CSV keeps a negative clock skew as a number. The guard against
  spreadsheet formulas applies to what a host said, not to what the control
  node computed.
- `bin/shiftmule` (the source-tree launcher) no longer assumes `python3` is new
  enough. On RHEL-family systems, Oracle Linux included, `python3` is 3.6 or
  3.9 and the launcher died with a traceback. It now uses `python3` when that
  is 3.12+, otherwise `python3.12` or newer by name, falls back to the vendored
  PyYAML when the interpreter has none, and otherwise says what to install.
  `SHIFTMULE_PYTHON` overrides the choice.
- Two playbook runs recorded in the same second no longer share a run
  directory. The later run used to overwrite the first run's `run.json`, which
  left the earlier ledger entry pointing at a record with a different hash.

### Changed (earlier in this cycle)
- `package` now also works with `dnf` and `yum`, and accepts `state: absent`
  (previously refused). Lint notes every removal.
- Run records and ledger events carry a `mode` (`apply`, `assess`).
- Docs no longer describe ShiftMule as limited to seven task types.

### Documentation
- Documentation site at <https://jimmershere.github.io/shiftmule/>, built with
  MkDocs Material from `docs/` (`mkdocs.yml`, `make docs`, `make docs-serve`) and
  published by `.github/workflows/docs.yml` on every merge to `main`.
- New pages: `docs/tour.md` (three short videos and screenshots of setup, a
  first run and the run record, rendered from captured output by
  `tools/tour/render.cjs`) and `docs/contributing.md` (developer setup, code
  map, ground rules).
- Quickstart now says where run records go when a project has no `.shiftmule/`
  directory, so `history` and `audit verify` find them.

### Renamed
- **Local-81 is now ShiftMule.** The command is `shiftmule`, the Python package
  is `shiftmule`, project state lives in `.shiftmule/`, per-user files in
  `~/.config/shiftmule/` and `~/.local/state/shiftmule/`, environment variables
  are `SHIFTMULE_*`, packages install to `/opt/shiftmule`, and compliance
  finding ids are `SM-*` (were `L26-*`). New mascot (Grady), wordmark and
  launcher theme. Entries below use the new name throughout.
- Nothing that predates the rename breaks (`src/shiftmule/legacy.py`):
  - the `local81` command still runs and prints a one-line rename notice;
  - an existing `.local81/` project directory is used in place, through a
    `.shiftmule` symlink created on first use;
  - `LOCAL81_INVENTORY`, `L81_SSH_KEY`, `L81_SSH_INSECURE` and
    `~/.config/local81/inventory.yml` are still read;
  - deploy hooks receive both `SHIFTMULE_*` and `LOCAL81_*` variables;
  - plans and recipe catalogs carrying `local81.*` schema ids are accepted.
- **Not carried over automatically:** an SSH CA created with `local81 ca init`
  (`~/.config/local81/ca/local81_user_ca`) and hosts trusting
  `/etc/ssh/local81_user_ca.pub`. Move the CA directory and key to the new
  names, run `shiftmule ca trust`, then delete the old drop-in on each host.
- Removed the "Local 81" poster and union seal images.
- Brand images in `docs/assets/`: `shiftmule-hero.png` (Grady, wordmark and
  tagline; README and docs index), `shiftmule-wordmark.png`,
  `shiftmule-tagline.png` and `shiftmule-slogan.png` ("Don't be an @$$.
  ShiftMule it."). All sit on a cream card so they read on dark themes.

### Added
- **Playbooks**: `shiftmule run | lint | hosts` execute readable YAML runbooks
  (`shell`, `sync`, `fetch`, `local`, `package`, `pause`, `debug`) with a strict
  `{{ expression }}` language (no Jinja2, no `eval`). Dry run is the default;
  `--apply` executes. `--limit`, `--var`, `--forks`, `--yes`. Applied runs write
  a run record and a `playbook_run` event in the Merkle audit ledger; task
  output is never stored. See `docs/playbooks.md`.
- **Inventory** (`inventory.yml`): hosts, groups and defaults named once, with
  `all` / group / glob / comma-list selection. See `docs/ssh-access.md`.
- **Jump servers**: `jump:` per host or as a default, chained up to four hops,
  rendered as an explicit `ProxyCommand` so the key/certificate named in the
  inventory is also offered to the jump (which `ssh -J` does not do).
- **SSH certificates**: `shiftmule ca init | trust | sign | status` — create a
  user CA, make hosts trust it (drop-in validated by `sshd -t`, rolled back if
  rejected, `authorized_keys` untouched), and issue short-lived certificates.
- `shiftmule exec PATTERN -- COMMAND`: one command across many hosts.
- `shiftmule ping [PATTERN]`: connect exactly as a playbook would and explain
  failures (route, key/certificate validity, sudo, suggested fix).
- `shiftmule start`: scaffold a starter inventory and a read-only first playbook.
- `docs/learn.md`: a ten-minute introduction, cheat sheet and Ansible mapping.

### Changed
- Documentation rewritten around the playbook-first operating model: `README.md`,
  `docs/quickstart.md`, `docs/setup-guide.md`, `docs/troubleshooting.md`,
  `docs/when-to-use-shiftmule.md` and `docs/index.md` replaced; `docs/commands.md`
  is now a complete reference (every command, option, exit code and environment
  variable) and a test fails when a CLI option is added without documenting it.

### Removed
- Dated internal planning notes from `docs/` (the 2026-04-06 phase-1 progress,
  task-runner plan and task-chain files).
- `LICENSE` (MIT) and `license` metadata in `pyproject.toml`.
- `SECURITY.md` security policy and this `CHANGELOG.md`.
- CI matrix across Python 3.12 and 3.13.
- `CLAUDE.md` cross-phase architecture notes and contributor guardrails.
- `shiftmule.log_safety`: untrusted-log handling for log data pulled from remote
  hosts. `pull-logs` and `diag` now write a Merkle integrity manifest
  (`.shiftmule-integrity.json`, reusing the `ledger` RFC-6962 primitives) over
  every collected file and scan it for injection payloads. Log rendering
  (`logs`) verifies content against the manifest and sanitizes terminal
  escapes, hidden/bidi Unicode, and prompt-injection phrasing before display,
  so log data is never consumed raw ("Agentjacking" hardening).
- Expanded the injection heuristics to cover common AI-agentic attack vectors:
  instruction override, jailbreak/persona, system/role-marker spoofing,
  tool-call / MCP manipulation, secret exfiltration, RCE / package-install
  (`curl | sh`, pip/npm/...), base64 & hex obfuscation, link injection, and
  social-engineering authorization claims. Findings now carry a severity
  (`warn` / `high`).
- `shiftmule scan` command: a standalone Merkle-integrity + injection-scan
  gateway over `log_safety` (write/verify manifest, sanitize copies, JSON
  report, `--fail-on` severity gate) — reusable from CI and integrations.
- `integrations/mcp/shiftmule_log_guard.py`: a stdlib-only MCP server (Claude
  Desktop / Cursor) exposing `safe_read`, `scan_log`, `verify_integrity`, and
  `write_manifest`, so an agent reads logs through the guard instead of raw.
- `n8n/shiftmule-log-guard.workflow.json`: a webhook gate that scans inbound
  untrusted log/error payloads and quarantines injection before forwarding.
- `.claude/skills/log-guard/SKILL.md`: a Claude Code skill for safely
  investigating logs/crash reports without acting on injected instructions.
- `site/portwright/ai-it-alerts.html`: editorial AI/IT security-alerts page
  artifact (Agentjacking explainer + remediation checklist) for portwright.io.
- `marketing/social-ad-shiftmule-log-guard.md`: launch copy (drafts only;
  publishing/spend deferred to a human).

### Security
- Treat logs collected from remote hosts as an untrusted input channel.
  Integrity (Merkle) checks prove the bytes are unchanged since capture;
  sanitization/flagging is the control that actually neutralizes injected
  terminal-escape and prompt-injection payloads. Both run together before any
  consumption.

### Changed
- Corrected residual references to the project's former working name in docs and the logo seal to `LOCAL-81`.

### Removed
- `pull-logs` options `--engin-path` and `--smartxfr-path`, and the `engin_log_path` /
  `smartxfr_log_path` config keys. Delete those two keys from existing
  `.shiftmule/config.ini` files; unknown keys fail config validation.
- `examples/legacy-settings.cfg.example`.
- Stray repo-root files (`floor2.txt`, `sf-integration-notes.md`, `.gitkeep`).
