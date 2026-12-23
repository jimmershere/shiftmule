# CLAUDE.md

Guidance for AI agents and contributors working in this repository.

## What ShiftMule is

ShiftMule is a lean, **operator-readable deploy and runbook control plane**, written
as a Python 3.12+ CLI. It is **push-based over SSH + rsync** — not an agent daemon.
A control node runs `shiftmule`; target hosts only need `sshd`, `python3`, `rsync`,
`find`, and `sha256sum`.

## Architecture map

- `src/shiftmule/cli.py` — argparse entrypoint (`shiftmule = shiftmule.cli:main`).
- `src/shiftmule/commands/` — one module per command group: `init`, `doctor`,
  `plan`, `deploy`, `pull`, `pull_logs`, `diag`, `db`, `compliance`, `history`,
  `logs`, `status`, `profiles`, `hooks`, `diff`, `guided`.
- `src/shiftmule/playbook/` — playbooks: `template.py` (strict `{{ }}` expressions),
  `inventory.py` (hosts, groups, jump/certificate SSH routing), `engine.py`
  (lint + runner), `resources.py` (state-describing task types: a read-only
  probe script and an enforce script each; `run --assess` runs probes only). Commands: `playbook` (`run`/`lint`/`hosts`/`exec`/`ping`),
  `ca` (SSH certificate authority), `start` (scaffold). Playbook runs are dry-run
  unless `--apply` (alias `--execute`).
- `src/shiftmule/yard/` — Yard: `census.sh` (POSIX sh, shipped as a file; keep it
  free of bashisms and GNU-only flags) + `census.py` (postcards under
  `.shiftmule/census/`), `contract.py` (a playbook's `needs:`, checked with
  `command -v`), `pack.py` (`audit pack`: one HTML evidence pack per change id).
  `src/shiftmule/change.py` is the change gate (`policy.require_change`,
  `--change`); it fails closed. Commands: `yard census|contract|platforms`, `audit pack`.
  `platforms.py` (tiers), `ladders.py` (checksum/copy selection) and `preflight.py`
  (tasks a host's kind cannot take) are the Unix-plan framework (`docs/unix-plan.md`).
  **Solaris 11.4 and illumos are `limited`**: resource scripts branch on `uname -s`
  (SMF, IPS, POSIX `file`/`line`), `playbook/tarcopy.py` copies without rsync, and
  `lab/sunos` runs all of it on real kernels (also in CI). Change a SunOS branch only
  with that lab green. **AIX is census-only**, never run on a real machine: every
  resource script refuses an AIX host at its first line (`_AIX_GATE`) unless the
  control node sets `SHIFTMULE_AIX_PREVIEW=1` (`platforms.aix_preview`). The slice
  behind that switch (POSIX `file`/`line`, tar copy with `cksum -h`, SRC read-only)
  is proved against stand-ins only: `tests/test_python_aix.py`, and `lab/aix` with
  its stand-in container. Do not default the switch on, claim a verb for AIX, or
  add `startsrc`/`stopsrc`/`installp` until `lab/aix` has passed on a real LPAR.
- `src/shiftmule/legacy.py` — the ONLY module that knows the former name
  (Local-81): `local81` command alias, `.local81/` adoption, old env vars and
  schema ids. Never write the old spelling anywhere else.
- `src/shiftmule/db/` — DB readiness/diag/backup for Oracle 19c, Postgres 17, SQLite.
- `src/shiftmule/compliance/` — read-only NIST/CMS-themed hardening scanners.
- `src/shiftmule/{config,state,models,runner,paths,policy,plan_integrity,...}.py` —
  core: config parsing/validation, run state, plan/exec runner, access policy.
- `bin/shiftmule` — source-tree launcher dispatching into the Python CLI.
- `.shiftmule/` (runtime) — `config.ini` + `config.yaml`, `plans/`, `runs/`, `state/`,
  `logs/`. Artifacts are owner-only (`0700` dirs, `0600` files).
- `docs/` — operator docs + `config-schema.md`, `plan-schema.md`, `commands.md`.
- `packaging/` — Debian + RPM scaffolds.

## How to verify changes

```bash
make test          # compile + baseline shell regression suite
make python-test   # pytest suite (needs .[dev])
make quality       # compile + security-check + lint + format-check + pytest
make full-shell-test  # every shell test (includes advanced/in-progress)
```

CI (`.github/workflows/ci.yml`) runs `make test`, `make python-test`, and
`make quality` on Python 3.12 and 3.13.

## Project conventions

- Mutating actions (deploy, `db backup`, etc.) are **dry-run / planned unless
  `--execute`** is supplied.
- **Secrets are never literals**: pass environment-variable names or external
  references, never raw passwords/tokens in config or plans.
- Config is strictly schema-validated by `doctor` and `deploy --check`; unknown
  sections/keys are errors.

## Cross-phase guardrails (from the improvement plan)

- **Stdlib-first.** Every new runtime dependency needs a one-line justification
  in the PR.
- **No phase may break** the shell regression suite or v1 plan compatibility.
- **Operator-readability is a feature.** On-disk artifacts stay human-greppable;
  any index/DB indexes files, it never replaces them.
- **Honesty over magic.** Non-idempotent, non-rollbackable, and always-run steps
  are labeled, never hidden.
- **Secrets never at rest** in anything ShiftMule writes (plans, manifests, logs).
