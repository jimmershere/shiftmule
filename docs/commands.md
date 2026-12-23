# ShiftMule command reference

Every command, option and behavior. New to the tool? Read
[learn.md](learn.md) first — this page is for looking things up.

## Overview

```
Orchestrate hosts (playbooks)
  shiftmule start [--hosts CSV] [--user NAME] [--jump HOST] [--certificate] [--dir DIR]
  shiftmule ping  [PATTERN] [-i INVENTORY] [--forks N]
  shiftmule hosts [PLAYBOOK] [-i INVENTORY] [--limit PATTERN] [--var K=V]
  shiftmule lint  PLAYBOOK... [-i INVENTORY]
  shiftmule run   PLAYBOOK [--apply] [--assess] [--change ID] [--strict-contract] [--limit PATTERN] [--var K=V] [--forks N] [--yes] [--quiet] [--no-record] [-i INVENTORY]
  shiftmule exec  PATTERN [--apply] [--become] [--change ID] [--forks N] [-i INVENTORY] -- COMMAND

Know the fleet first (yard)
  shiftmule yard census   [PATTERN] [--forks N] [--no-record] [-i INVENTORY]
  shiftmule yard contract PLAYBOOK [--probe] [--max-age HOURS] [--strict-contract] [--limit PATTERN] [--var K=V] [--forks N] [-i INVENTORY]
  shiftmule yard platforms

SSH access
  shiftmule keys <ensure|check|copy> [--path PATH] [--hosts CSV] [--hosts-file PATH] [--execute]
  shiftmule onboard --hosts CSV [--hosts-file PATH] [--path PATH] [--execute]
  shiftmule ca <init|trust|sign|status> [--ca-dir DIR] [--execute]

Deploy files (plans)
  shiftmule init [--import PATH] [--force] [--project NAME] [--guided]
  shiftmule doctor [--plan PATH] [--fleet]
  shiftmule plan [--scope NAME] [--format json] [--stdout] [--ci] [--summary]
  shiftmule deploy (--plan PATH | --latest) [options]
  shiftmule diff PLAN_A PLAN_B
  shiftmule rollback RUN_ID [--execute]
  shiftmule pull [--scope NAME] [--hosts host1,host2] [--rsync-opts OPTS] [--dry-run]

Observe and prove
  shiftmule status
  shiftmule history [--limit N]
  shiftmule logs RUN_ID [--host NAME]
  shiftmule audit <verify|root|show|prove|emit|pack> [options]
  shiftmule pull-logs [options]
  shiftmule diag [options]
  shiftmule scan PATH... [options]

Govern and maintain
  shiftmule compliance <report|inventory|harden-plan> [options]
  shiftmule db <doctor|inventory|tools|monitor|diag|backup|report|audit> [options]
  shiftmule schedule <add|list|remove|doctor> [options]
  shiftmule gc [--keep N] [--max-age-days D] [--execute]
  shiftmule hooks
  shiftmule profiles
  shiftmule profile create NAME
  shiftmule ui <semaphore-render|n8n-render|stack-render> [options]
```

Global option:

```
shiftmule --profile PROFILE <command>
```

Use `--profile` to apply a profile overlay from `.shiftmule/profiles/` when the command supports it.
For `run` and `exec` the profile's `policy:` block decides whether `--apply`
needs a change id; see [Yard](yard.md#change-stamp).

### Rules that hold everywhere

- **Nothing changes unless you say so.** Playbook commands (`run`, `exec`) are a
  dry run without `--apply`. Every other mutating command is planned without
  `--execute`. `run` and `exec` accept `--execute` as an alias for `--apply`.
- **Agentless.** Targets need `sshd`, `rsync` and a POSIX shell. Plan-based
  deploys also use `find` and `sha256sum`.
- **No passwords.** `become` is `sudo -n`. ShiftMule never prompts for, types or
  stores a sudo or SSH password.
- **Unknown keys are errors** in playbooks, inventories and config.
- **Colour** is used on a terminal; set `NO_COLOR=1` to turn it off.

### Exit codes (playbook commands)

| Code | Meaning |
| --- | --- |
| `0` | Success. For a dry run: the playbook is valid and hosts resolved. |
| `1` | A host failed or was unreachable; a playbook did not lint; the inventory is invalid. |
| `3` | `run --assess` found at least one resource that is not as described. |
| `4` | The `needs:` contract skipped every host, or skipped any host under `--strict-contract`. A host failure (`1`) takes precedence. |
| `64` | Usage error: `--limit` matched no host, `exec` was given no command, or `--apply` was refused by the change gate (no `--change`, or an id that does not match the pattern). |
| `2` | Bad command line (argparse). |

### Host patterns

`PATTERN`, `--limit` and a playbook's `hosts:` all take the same thing: a host
name, a group name, a glob (`web*`), `all`, or a comma list of those. Hosts run
in inventory order, each at most once. A pattern that matches nothing is an
error, never an empty successful run.

### The inventory

Found in this order: `-i/--inventory PATH`, `$SHIFTMULE_INVENTORY`,
`./inventory.yml`, `./inventory.yaml`, `./.shiftmule/inventory.yml`,
`./.shiftmule/inventory.yaml`, `~/.config/shiftmule/inventory.yml`. A file named
explicitly must exist; otherwise a missing inventory just means playbooks must
carry inline hosts. Format and every key: [ssh-access.md](ssh-access.md).

### Environment variables

| Variable | Effect |
| --- | --- |
| `SHIFTMULE_INVENTORY` | Inventory path, when `-i` is not given. |
| `SHIFTMULE_SSH_KEY` | Private key for hosts that name no `identity`. |
| `SHIFTMULE_SSH_INSECURE=1` | Host-key policy `accept-new` for this command (first enrolment only). |
| `SHIFTMULE_AIX_PREVIEW=1` | Lets the unproven AIX slice run on AIX hosts for this command. For `lab/aix` only: nothing in it has run on a real AIX system. See [the plan](unix-plan.md#the-switch). |
| `XDG_STATE_HOME` | Where run records go outside a project (default `~/.local/state`). |
| `NO_COLOR` | Disable colour. |
| any `NAME=value` | Readable in playbooks as `{{ NAME }}` (lowest precedence). |

### Renamed from Local-81

ShiftMule was called Local-81 until December 2026. Old setups keep working:

| Before | Now | Still honoured? |
| --- | --- | --- |
| `local81 …` | `shiftmule …` | Yes — the old command runs and prints a one-line notice. |
| `.local81/` | `.shiftmule/` | Yes — an existing directory is used in place through a `.shiftmule` symlink created on first use. |
| `LOCAL81_INVENTORY`, `L81_SSH_KEY`, `L81_SSH_INSECURE` | `SHIFTMULE_INVENTORY`, `SHIFTMULE_SSH_KEY`, `SHIFTMULE_SSH_INSECURE` | Yes — read when the new name is unset. |
| `~/.config/local81/inventory.yml` | `~/.config/shiftmule/inventory.yml` | Yes — used when the new file does not exist. |
| `LOCAL81_PLAN`, `LOCAL81_RUN_ID`, … in hooks | `SHIFTMULE_PLAN`, `SHIFTMULE_RUN_ID`, … | Yes — hooks receive both. |
| `local81.*` schema ids in plans and catalogs | `shiftmule.*` | Yes — accepted on read; new files use the new ids. |
| `~/.config/local81/ca/`, `/etc/ssh/local81_user_ca.pub` | `~/.config/shiftmule/ca/`, `/etc/ssh/shiftmule_user_ca.pub` | **No** — move the CA and re-run `shiftmule ca trust`. |
| `~/.local/state/local81/` | `~/.local/state/shiftmule/` | **No** — move the directory to keep run history together. |
| compliance ids `L26-*` | `SM-*` | No — reports use the new ids. |

---

## `shiftmule start`

Scaffold a first project: `inventory.yml` and a read-only `playbooks/hello.yml`.

```bash
shiftmule start --hosts web1.example.com,web2.example.com --user deploy
shiftmule start --hosts web1,web2 --jump ops@bastion.example.com --certificate
```

| Option | Meaning |
| --- | --- |
| `--hosts CSV` | Hosts to list. Each short name is the part before the first dot. Without it a placeholder `web1` is written and a warning printed. |
| `--user NAME` | Login user on the hosts. Default: your own user name. |
| `--jump HOST` | Reach every host through this jump server (`[user@]host[:port]`). Adds the jump to the inventory with `jump: none` and sets it as the default. |
| `--certificate` | Set the default `certificate:` to `~/.ssh/id_ed25519-cert.pub` (issue it with `shiftmule ca sign`). |
| `--dir DIR` | Where to write. Default: the current directory. |

Behavior: never overwrites an existing file — it says which were left alone.
Prints the three commands to try next. Always exits `0`.

## `shiftmule ping`

Connect to hosts exactly as a playbook would, and explain any failure.

```bash
shiftmule ping            # every host
shiftmule ping web        # a group
```

| Option | Meaning |
| --- | --- |
| `PATTERN` | Hosts to probe. Default `all`. |
| `-i, --inventory PATH` | Inventory file. |
| `--forks N` | Hosts probed at once. Default `5`. |

For each host it prints the route (`control -> bastion -> web1`), the key in
use and whether the file exists, the certificate's validity window and
principals (or `EXPIRED`), the host-key policy, and then either `reachable;
passwordless sudo: yes|no` or the last line `ssh` said plus a suggested fix and
the exact `ssh` command to try by hand. Read-only: it runs `echo` and
`sudo -n true` on the target. Exits `1` if any host is unreachable or no
inventory is found.

## `shiftmule hosts`

Show hosts and how each is reached.

```bash
shiftmule hosts                    # the whole inventory, with groups
shiftmule hosts playbooks/web.yml  # only what this playbook targets
```

| Option | Meaning |
| --- | --- |
| `PLAYBOOK` | Optional. Without it the inventory is listed. |
| `-i, --inventory PATH` | Inventory file. |
| `--limit PATTERN` | Only these hosts. |
| `--var K=V` | Variable for playbooks whose `hosts:` use `{{ }}` (repeatable). |

Columns: name, `user@address[:port]`, authentication (`certificate`, `key` or
`ssh defaults`), route. Opens no connection.

## `shiftmule lint`

Validate one or more playbooks without touching a host.

```bash
shiftmule lint playbooks/*.yml
```

| Option | Meaning |
| --- | --- |
| `PLAYBOOK...` | One or more files. |
| `-i, --inventory PATH` | Inventory file, used to check `hosts:` patterns. |

Checks structure, unknown keys, task shapes, that `hosts:` patterns resolve, and
that every `{{ expression }}` parses. Prints notes for things that are legal but
worth knowing: variables that must come from `--var` or the environment, every
`delete: true`, every `local` task (runs on the control node), every `package`
task (needs sudo). Exits `1` if any file has a problem. `run` lints first and
refuses a playbook that fails.

## `shiftmule run`

Run a playbook. **Dry run unless `--apply`.**

```bash
shiftmule run playbooks/web.yml                          # print what would happen
shiftmule run playbooks/web.yml --apply --limit web1     # one host first
shiftmule run playbooks/web.yml --apply --forks 5 --var release=2026.13
shiftmule run playbooks/nightly.yml --apply --yes --quiet   # timers, CI
```

| Option | Meaning |
| --- | --- |
| `PLAYBOOK` | The playbook file. |
| `--apply`, `--execute` | Contact the hosts and execute. |
| `--check` | Explicit dry run (the default; accepted for symmetry). |
| `--assess` | Connect read-only and report each [resource](resources.md) as compliant or drifted. Changes nothing; actions are not run. Writes a run record. Exit `3` on drift. |
| `--limit PATTERN`, `--host PATTERN` | Only these of the playbook's hosts. |
| `--var K=V` | Set or override a variable. Repeatable. `true/false/yes/no/on/off`, integers and `none/null` are converted; everything else is a string. |
| `--forks N` | Hosts run at once. Default `1` (in order, output live). With more, each host's output is printed as one block when it finishes. |
| `-y, --yes` | Auto-approve `pause` tasks. Required when there is no terminal. |
| `-q, --quiet` | Suppress normal output (errors that stop the run before it starts are still shown); rely on the exit code. |
| `--no-record` | Do not write a run record or ledger entry. |
| `--change ID` | Stamp the run record and ledger entry with a change id (e.g. `CHG-10482`). Required for `--apply` when `policy.require_change` is on. Accepted on `--assess` too, so an assessment can sit in the same [evidence pack](yard.md#evidence-pack). |
| `--strict-contract` | Exit `4` if the playbook's `needs:` contract skipped any host. |
| `-i, --inventory PATH` | Inventory file. |

Behavior:

- **Change gate.** When `policy.require_change` is on (project config or
  `--profile`), `--apply` without `--change ID` exits `64` before any host is
  contacted and before anything is written. Dry runs and `--assess` are exempt.
  Off by default. See [Yard](yard.md#change-stamp).
- **Contract.** A playbook that declares `needs:` gets a matrix of hosts
  against commands. A host missing one is skipped and named; the others run.
  A dry run reads census postcards only and opens no socket for this. A
  playbook without `needs:` is not checked at all. See [Yard](yard.md#contract).

- **Dry run** opens no socket. `shell`, `sync` and `fetch` print the exact
  `ssh`/`rsync` argv; a [resource](resources.md) prints the state it would
  ensure; `pause` prints the question; registered variables hold the
  placeholder `<dry-run>`. Nothing is recorded.
- **Assess** (`--assess`) checks each host is reachable, then reads the current
  state of every resource and reports it as compliant or drifted. Nothing is
  changed and actions are not run.
- **Apply** first checks each host is reachable (an unreachable host is reported
  and skipped; the others still run), then runs tasks in order.
- A failing task **stops that host**; other hosts continue. `ignore_errors: true`
  turns a failure into a warning.
- A playbook containing `pause` runs one host at a time unless `--yes` is given,
  even with `--forks`.
- The summary gives one line per host — `ok`, `changed`, `failed`,
  `unreachable`, `skipped` (refused by the contract, with the missing
  commands), or `planned` for a dry run — with task counts: `changed`,
  `ran` (a `shell`/`local` that ran; whether it changed anything is unknown),
  `ok`, `skipped`, `ignored`, `failed`.
- An applied run writes `.shiftmule/runs/<UTC-timestamp>-run/run.json` (mode
  `0600`) and appends a `playbook_run` event to the audit ledger. The record
  holds task names, types, statuses, return codes and seconds — never task
  output. In a directory with no `.shiftmule/`, records go to
  `$XDG_STATE_HOME/shiftmule/` instead.

Task types, attributes and the expression language: [playbooks.md](playbooks.md).

## `shiftmule exec`

Run one shell command on many hosts. **Dry run unless `--apply`.**

```bash
shiftmule exec web --apply -- uptime
shiftmule exec all --apply --become -- systemctl is-active ssh
shiftmule exec 'db*' -- df -h /var        # dry run: shows the ssh command
```

| Option | Meaning |
| --- | --- |
| `PATTERN` | Hosts to run on (inventory required). |
| `-- COMMAND` | Everything after `--` is the remote command, verbatim; its own flags are not parsed by ShiftMule. |
| `--apply`, `--execute` | Actually run it. |
| `--become` | Run under `sudo -n`. |
| `--forks N` | Hosts at once. Default `5`. |
| `--change ID` | Change id. Required for `--apply` when `policy.require_change` is on. |
| `-i, --inventory PATH` | Inventory file. |

Output and exit codes are those of `run`. `exec` writes no run record, with one
exception: an `--apply` stamped with `--change` is recorded and chained into the
ledger so the change can be shown later. The record says an ad-hoc command ran
and on which hosts. It does not keep the command text, which may carry a secret.

## `shiftmule yard`

Know which hosts can take a playbook before the change window opens. Both
subcommands only read. Full guide: [yard.md](yard.md).

```bash
shiftmule yard census --forks 8                 # ask every host what it is
shiftmule yard contract playbooks/baseline.yml  # who can take this playbook
```

### `yard census`

Runs one POSIX `sh` script on each host over the usual SSH route and keeps the
answers on the control node. Nothing is written on the host.

| Option | Meaning |
| --- | --- |
| `PATTERN` | Hosts to ask. Default `all`. |
| `--forks N` | Hosts asked at once. Default `8`. |
| `--no-record` | Print only: keep no postcards and append no ledger entry. |
| `-i, --inventory PATH` | Inventory file. |

Writes `.shiftmule/census/census-<UTC>.jsonl` (one postcard per host) and a
`.csv` beside it, both mode `0600`, and appends a `yard_census` ledger event
holding the host count and the SHA-256 of the JSONL. Exit `1` if any host did
not answer.

### `yard contract`

Prints, for one playbook, which hosts have every command its `needs:` lists.

| Option | Meaning |
| --- | --- |
| `PLAYBOOK` | The playbook file. |
| `--probe` | Ask every host now with `command -v`, even if a census postcard from this shift exists. |
| `--max-age HOURS` | How old a postcard may be and still count as this shift. Default `12`. |
| `--strict-contract` | Exit `4` if any host is refused. |
| `--limit PATTERN`, `--var K=V`, `--forks N` | As for `run`. |
| `-i, --inventory PATH` | Inventory file. |

A host with a fresh postcard is answered from it and no SSH session is opened.
Any other host gets one read-only `command -v` probe. Exit `1` if a host could
not be asked.

### `yard platforms`

Prints what ShiftMule can do on each kind of host — `supported` (Linux with GNU
tools and systemd), `limited` (Solaris 11.4 and illumos), `census-only` (AIX
7.2 / 7.3) or `untested` —
and which tier the latest census put each of your hosts in. It takes no options,
reads local files only and contacts nothing. See
[Supported systems](platforms.md) and [the Unix plan](unix-plan.md).

## `shiftmule keys`

The control node's SSH key.

```bash
shiftmule keys ensure --execute                    # create an ed25519 key if absent
shiftmule keys check                               # presence, permissions, agent
shiftmule keys copy --hosts web1,web2 --execute    # authorize it with ssh-copy-id
```

| Option | Applies to | Meaning |
| --- | --- | --- |
| `--path PATH` | all | Private key path. Default: `[ssh].identity_file` from config, else `~/.ssh/id_ed25519`. |
| `--type TYPE` | `ensure` | Key type for `ssh-keygen`. Default `ed25519`. |
| `--comment TEXT` | `ensure` | Key comment. |
| `--hosts CSV` | `copy` | Hosts to authorize the key on. |
| `--hosts-file PATH` | `copy` | Hosts, one per line. |
| `--execute` | `ensure`, `copy` | Do it; otherwise the action is only planned. |

`ensure` never overwrites an existing key and fixes permissions to `0600`/`0644`.
`copy` is the one step where a host's password is typed — by you, into
`ssh-copy-id`, once per host.

## `shiftmule onboard`

Bring hosts to a usable state in one pass: key → `ssh-copy-id` → read-only
uptime and tooling sweep → readiness report.

```bash
shiftmule onboard --hosts web1,web2            # plan + read-only sweep
shiftmule onboard --hosts web1,web2 --execute  # also create/copy the key
```

| Option | Meaning |
| --- | --- |
| `--hosts CSV` | Hosts to onboard. |
| `--hosts-file PATH` | Hosts, one per line. |
| `--path PATH` | Private key path (as for `keys`). |
| `--type TYPE` | Key type. Default `ed25519`. |
| `--connect-timeout SECONDS` | Per-host SSH connect timeout. Default `5`. |
| `--execute` | Generate and copy keys; without it, plan and sweep only. |

## `shiftmule ca`

SSH certificate authority: short-lived certificates instead of scattered keys.
Background and the three-command setup: [ssh-access.md](ssh-access.md).

```bash
shiftmule ca init --execute          # create the CA (asks for a passphrase)
shiftmule ca trust all --execute     # hosts trust it
shiftmule ca sign --execute          # certify your key for 16 hours
shiftmule ca status                  # is my certificate still valid?
```

| Option | Applies to | Meaning |
| --- | --- | --- |
| `--ca-dir DIR` | all | CA directory. Default `~/.config/shiftmule/ca`. |
| `--execute` | `init`, `trust`, `sign` | Do it; otherwise the action is only planned. |
| `--no-passphrase` | `init` | Create the CA key without a passphrase. For automation; prints a warning. |
| `PATTERN` | `trust` | Hosts that should trust the CA. Default `all`. |
| `-i, --inventory PATH` | `trust`, `sign` | Inventory file. |
| `--key PATH` | `sign` | Public key to certify. Default `~/.ssh/id_ed25519.pub`. |
| `--principals CSV` | `sign` | Login users the certificate may be. Default: every `user` in the inventory. |
| `--validity SPEC` | `sign` | `ssh-keygen -V` interval. Default `+16h`. Examples: `+1h`, `+52w`. |
| `--id NAME` | `sign` | Identity written to the host's auth log at each login. Default `you@thishost`. |
| `--cert PATH` | `status` | Certificate to inspect. Default `~/.ssh/id_ed25519-cert.pub`. |

Behavior:

- **`init`** writes `shiftmule_user_ca` (mode `0600`) and `shiftmule_user_ca.pub`.
  If a CA exists it is left alone. Without `--no-passphrase` it needs a terminal
  to ask for the passphrase and refuses without one.
- **`trust`** runs on each host under `sudo -n`: writes the CA *public* key to
  `/etc/ssh/shiftmule_user_ca.pub` and
  `/etc/ssh/sshd_config.d/50-shiftmule-user-ca.conf`, runs `sshd -t`, reloads sshd
  only if valid (otherwise removes the drop-in and reloads nothing), then
  confirms with `sshd -T` that the CA is in effect. Re-running is a no-op.
  `authorized_keys` is never touched. It stops with an explanation on a host
  whose `sshd_config` does not include `sshd_config.d/`, or where another
  `TrustedUserCAKeys` line takes precedence.
- **`sign`** writes `<key>-cert.pub` beside the public key — where `ssh` looks
  for it automatically — and prints its validity and principals.
- **`status`** exits `0` only when a CA is present and the certificate is valid.

---

## `shiftmule audit`

The tamper-evident ledger at `.shiftmule/audit/ledger.jsonl`. Every applied
deploy and playbook run appends one hash-chained entry. Details:
[audit-ledger.md](audit-ledger.md).

| Subcommand | Does | Options |
| --- | --- | --- |
| `verify` | Recompute the hash chain and Merkle root; report tampering. | `--hmac-key-ref REF` — secret reference for the HMAC signing key. |
| `root` | Print the Merkle root, chain head and entry count. | |
| `show` | Print recent entries. | `--limit N` (default `10`). |
| `prove` | Emit and verify an inclusion proof for one entry. | `--run-id ID` or `--seq N`. |
| `emit` | POST a signed receipt to a collector over HTTPS. | `--to URL`, `--dry-run` (print instead of send), `--hmac-key-ref REF`. |
| `pack` | Write one HTML evidence pack for a change id: playbooks, task names, hosts applied, hosts skipped and why, Merkle root. No command output. See [Yard](yard.md#evidence-pack). | `--change ID` (required), `--out PATH` (default `.shiftmule/audit/packs/ID.html`). |

The ledger is read from the same place run records are written: the project's
`.shiftmule/` when there is one, otherwise `$XDG_STATE_HOME/shiftmule/`.

## `shiftmule ui`

Render configuration for an external front end; the CLI stays the engine. See
[ui-semaphore-n8n.md](ui-semaphore-n8n.md).

| Subcommand | Does | Options |
| --- | --- | --- |
| `semaphore-render` | Semaphore project and template config (PostgreSQL 17, TLS). | `--db-host`, `--db-port` (5432), `--db-name` (semaphore), `--db-user` (semaphore), `--db-sslmode` (verify-full), `--db-password-ref REF`, `--key-custody shiftmule\|vault\|semaphore`, `--accept-key-custody`, `--shiftmule-bin`, `--out-dir`, `--catalog` |
| `n8n-render` | One importable n8n workflow per catalog category. | `--catalog`, `--out-dir` |
| `stack-render` | A runnable Semaphore + PostgreSQL stack, launcher page and fleet compose. | `--catalog`, `--db-password-ref REF`, `--out-dir` |

Passwords are always secret references (`env://`, `bao://`, `delinea://`), never
literals.

---

## `shiftmule init`

Initializes the `.shiftmule/` workspace directory structure and generates `config.ini` by importing a legacy `settings.cfg` or a modern config. Guided mode also writes a matching `config.yaml` mirror.

| Flag | Description |
|---|---|
| `--import PATH` | Path to legacy or modern config to import |
| `--force` | Overwrite existing `.shiftmule/config.ini` |
| `--project NAME` | Override project name in generated config |
| `--guided` | Launch the interactive guided setup flow instead of importing config |

---

## `shiftmule plan`

Generates a deployment plan from `.shiftmule/config.ini` and writes it to `.shiftmule/plans/`.

| Flag | Description |
|---|---|
| `--scope NAME` | Restrict plan to a single scope |
| `--format json` | Output format (only `json` supported) |
| `--stdout` | Print plan JSON to stdout in addition to writing file |
| `--ci` | Print plan JSON to stdout only, skip writing file |
| `--summary` | Print a compact one-liner per step instead of full JSON |

### `--summary` output format

When `--summary` is specified, one line per step is printed to stdout:

```
step_id | type | timeout | status
```

- `step_id` — stable step identifier (e.g. `scope:myapp:0001`)
- `type` — step type: `mkdir`, `rsync`, or `remote_cmd`
- `timeout` — per-step timeout in seconds, or `-` if not set
- `status` — always `pending` for a newly generated plan

The plan file is still written to `.shiftmule/plans/` unless `--ci` is also set.

Example output:

```
scope:web:0001 | mkdir | - | pending
scope:web:0002 | rsync | - | pending
scope:web:0003 | rsync | 30 | pending
```

---

## `shiftmule deploy`

Executes a deployment plan.

Before any steps run, deploy enforces the configured `[access]` policy from `.shiftmule/config.ini`. A deploy is blocked when the current operator is denied by user/group policy or when selected plan steps include `remote_cmd` while `access.allow_remote_cmd = false`.

| Flag | Description |
|---|---|
| `--plan PATH` | Path to a specific `.plan.json` file |
| `--latest` | Use the most recently generated plan file |
| `--dry-run` | Print steps without executing |
| `--scope NAME` | Execute only steps for the named scope |
| `--max-parallel N` | Max concurrent workers (CLI default: 1) |
| `--step-timeout SECS` | Default timeout per step in seconds |
| `--rollback-on-failure` | On failure, execute rollback cmds for successful prior steps |
| `--fail-fast` / `--no-fail-fast` | Override `fail_fast` behavior |
| `--check` | Validate the plan, config schema, access policy, execution inputs, and (for v2 plans) re-gather facts to report target drift before running steps |
| `--allow-drift` | With `--check`: report a target diverging from the plan's desired state as a warning instead of failing |
| `--hosts-file PATH` | Restrict execution to hosts listed in a file |
| `--parallel` | Enable parallel host execution where supported |
| `--forks N` | Fleet mode: max hosts executing concurrently within a batch (default 5) |
| `--serial N\|N%` | Fleet mode: rolling batch size; batches run sequentially (default: one batch) |
| `--max-fail N\|N%` | Fleet mode: abort new batches once failures reach the threshold (default 0 = first failure) |
| `--limit GLOB` | Fleet mode: restrict to plan hosts matching a glob pattern |
| `--notify` | Emit notification output for wrapped/operator workflows |
| `--quiet` | Reduce normal progress chatter |

Any of `--forks`, `--serial`, `--max-fail`, or `--limit` activates **fleet
mode**: the plan's distinct step hosts become the fleet, are partitioned into
rolling `--serial` batches, and each batch runs up to `--forks` hosts at once.
After every batch the cumulative failure count is checked against `--max-fail`;
once breached, remaining hosts are marked `skipped` and no new batch starts. A
final summary reports `ok / changed / unchanged / failed / skipped`, and each
host's steps are written to `.shiftmule/runs/<run-id>/<host>.log` (view with
`shiftmule logs <run-id> --host <host>`). See [Fleet execution](fleet.md).

### Recommended first live deploy

```bash
shiftmule deploy --plan .shiftmule/plans/<plan-id>.plan.json --scope main --dry-run --fail-fast
shiftmule deploy --plan .shiftmule/plans/<plan-id>.plan.json --scope main --fail-fast
```


---

## `shiftmule db`

Manages database operational checks and reports for configured Oracle 19c, PostgreSQL 17, and SQLite targets.

Subcommands:

- `doctor` — validate target config, discover tools, and run safe readiness checks
- `inventory` — list configured targets and tool availability
- `tools` — show database tool discovery status
- `monitor` — emit monitoring readiness plans
- `diag` — run or plan diagnostics
- `backup` — plan backups, or execute supported SQLite backups with `--execute`
- `report` — write normalized JSON and text reports
- `audit` — emit audit/compliance readiness checks

Common options:

| Flag | Description |
|---|---|
| `--config PATH` | Config file to read, default `.shiftmule/config.ini` with YAML fallback |
| `--target NAME` | Restrict to one database target |
| `--engine oracle19c|postgres17|sqlite` | Restrict by engine |
| `--output-dir DIR` | Artifact root, default `.shiftmule/db` |
| `--format text|json` | Terminal output format |
| `--quick` | Skip slower checks where supported |
| `--execute` | Required for state-changing actions |
| `--backup-path PATH` | Destination for executable SQLite backups |

Reports are written under `.shiftmule/db/<run-id>/summary.json` and `report.txt`.

Oracle and PostgreSQL support is intentionally CLI-oriented. ShiftMule discovers tools and emits redacted command plans for SQL*Plus/SQLcl, RMAN, Data Pump, AHF/ORAchk, `psql`, native PostgreSQL backup tools, Barman, pgBackRest, exporters, and pgBadger without requiring live services in CI. SQLite uses Python stdlib `sqlite3` for read-only PRAGMA diagnostics and optional online backup.

Examples:

```bash
shiftmule db doctor
shiftmule db tools --engine oracle19c
shiftmule db diag --target app-sqlite --quick
shiftmule db backup --target app-sqlite --backup-path .shiftmule/db/app.sqlite.bak --execute
```

---

## `shiftmule status`

Shows the current deployment run state:

- Any active runs (in-progress, based on presence of run.json in run dirs)
- Last run result (pass/fail)
- Last run timestamp
- Last run ID

**State sources (in order of priority):**

1. `~/.shiftmule/state.json` — global state file (written by external integrations)
2. `/tmp/shiftmule-state.json` — fallback temp state file
3. `.shiftmule/runs/` — scans the latest `run.json` in the local project

**State file format** (`~/.shiftmule/state.json`):

```json
{
  "last_run_id": "20260101T000000Z-12345",
  "last_result": "pass",
  "last_run_at": "2026-01-01T00:01:00Z",
  "last_rc": 0
}
```

Example output:

```
ShiftMule status
============

Active runs:
  None right now.

Latest run:
  Run ID: 20260101T000000Z-12345
  Result: pass
  Exit code: 0
  Finished: 2026-01-01T00:01:00Z
```

---

## `shiftmule pull`

Pulls files back from remote hosts using the current project config.

| Flag | Description |
|---|---|
| `--scope NAME` | Restrict pull to a named scope |
| `--hosts host1,host2` | Restrict to specific hosts |
| `--rsync-opts OPTS` | Extra rsync options to append |
| `--dry-run` | Print the pull actions without executing |

Use this when you need reverse sync from a remote system back into the local workspace.

---

## `shiftmule history`

Shows recent deployment runs, newest first.

| Flag | Description |
|---|---|
| `--limit N` | Maximum number of runs to show (default: 20) |

---

## `shiftmule pull-logs`

Collects remote application logs into a local destination folder.

| Flag | Description |
|---|---|
| `--settings PATH` | Legacy settings file to read (default: `./settings.cfg`) |
| `--hosts host1,host2` | Restrict to specific hosts |
| `--dest PATH` | Local destination directory |
| `--jboss-path PATH` | Override JBoss log path |
| `--apache-path PATH` | Override Apache log path |

After collection, `pull-logs` writes a Merkle integrity manifest
(`.shiftmule-integrity.json`) over the pulled tree and scans every file for
injection content. Logs from remote hosts are untrusted input: integrity
proves the bytes are unchanged since capture, while the scan/sanitization is
what neutralizes terminal-escape and prompt-injection payloads. See
`SECURITY.md` → "Untrusted log data".

---

## `shiftmule diag`

Runs remote diagnostics against one or more hosts.

| Flag | Description |
|---|---|
| `--project NAME` | Project label for the diagnostic bundle |
| `--hosts host1,host2` | Restrict to specific hosts |
| `--diag-type TYPE` | Diagnostic type, for example `strace` |
| `--pid PID` | Process ID for targeted diagnostics |
| `--duration VALUE` | Capture duration, for example `20s` |
| `--remote-cmd CMD` | Custom remote command override |
| `--out-dir PATH` | Local output directory |
| `--ssh-user USER` | Override SSH user |
| `--include-disabled` | Include hosts marked disabled in config |
| `--dry-run` | Print the diagnostic actions without executing |

---

## `shiftmule logs`

Shows detailed step-by-step output for a single run. `RUN_ID` may be a full run ID or an unambiguous prefix.

Remote command output and per-host logs are sanitized before display (ANSI
escapes, hidden/bidi Unicode, prompt-injection phrasing are flagged and
neutralized) and, when a run directory carries an integrity manifest, verified
against it. A warning banner is printed when content is flagged or fails
integrity.

---

## `shiftmule scan`

Merkle integrity + injection scan for untrusted log data. A standalone gateway
over the same `log_safety` engine that guards `pull-logs` / `diag` / `logs`, so
it is reusable from CI, an n8n node, a Claude Code skill, or the bundled MCP
server. It never executes anything it finds.

| Flag | Description |
|---|---|
| `paths...` | Files or directories to scan |
| `--manifest-dir DIR` | Directory whose integrity manifest to write/verify |
| `--write-manifest` | Write a Merkle integrity manifest over the directory |
| `--verify` | Verify content against an existing integrity manifest |
| `--sanitize-to PATH` | Write sanitized (inert) copies of scanned files |
| `--json` | Emit a machine-readable JSON report |
| `--fail-on {never,warn,high}` | Minimum severity that exits non-zero (default `high`) |
| `--quiet` | Suppress human-readable output |

Exit codes: `0` clean, `3` injection findings at/above the threshold, `4`
integrity failure. Example as a CI gate over collected logs:

```bash
shiftmule scan .shiftmule/pulled-logs --verify --fail-on high
```

See `integrations/` for the n8n Log Guard workflow, the Claude Desktop MCP
server, and the `log-guard` Claude Code skill that wrap this engine, and
`SECURITY.md` → "Untrusted log data".

---

## `shiftmule diff`

Compares two generated plan files.

Usage:

```bash
shiftmule diff .shiftmule/plans/old.plan.json .shiftmule/plans/new.plan.json
```

Use this when you want a quick before/after check on plan generation changes.

---

## `shiftmule schedule`

Renders operator-installable **systemd** `.service` + `.timer` units for
recurring shiftmule commands. ShiftMule never installs or runs a scheduler itself;
it emits plain files into `.shiftmule/schedules/` that you copy into
`/etc/systemd/system`. See [Scheduling & triggers](scheduling.md).

Subcommands:

```bash
shiftmule schedule add NAME --command "<argv>" --on-calendar "<spec>" \
    [--notify-url URL] [--description TEXT] [--working-dir DIR]
shiftmule schedule list
shiftmule schedule remove NAME
shiftmule schedule doctor
```

The rendered wrapper runs the command under `flock -n`, so a slow run never
overlaps the next timer fire. An optional `--notify-url` becomes a best-effort
`ExecStartPost` webhook (e.g. to n8n).

---

## `shiftmule rollback`

Reverses a **completed** deploy run after the fact, using the per-step rollback
commands recorded in its `run.json`. Like every mutating action it is **dry-run
unless `--execute`**. See [Rollback](rollback.md).

```bash
shiftmule rollback RUN_ID            # show the reverse plan only
shiftmule rollback RUN_ID --execute  # apply it, writing a new rollback.json record
```

Only steps that recorded a concrete rollback command (today: a `cp -a` restore
from the rsync `--backup` copy) are reversed, in LIFO order. Steps that made no
change, did not succeed, were skipped, or have no recorded reverse command are
surfaced as explicit **skips with a reason** — never silently treated as undone.

---

## `shiftmule gc`

Prunes old run directories under `.shiftmule/runs/` by **count** and/or **age**.
Dry-run unless `--execute`.

```bash
shiftmule gc --keep 20                 # preview: keep newest 20, drop the rest
shiftmule gc --max-age-days 90         # preview: drop anything older than 90 days
shiftmule gc --keep 20 --max-age-days 90 --execute
```

With both bounds set, a run survives only if it is within the newest `--keep`
*and* younger than `--max-age-days`. With neither, nothing is pruned.

---

## `shiftmule hooks`

Lists supported hook paths and whether each hook is installed and executable.

---

## `shiftmule profiles`

Lists available profile overlays from `.shiftmule/profiles/`.

---

## `shiftmule profile create`

Creates a scaffold profile file at `.shiftmule/profiles/<name>.yaml`.

---

## `shiftmule doctor`

Checks environment health and optionally validates a plan file schema.

| Flag | Description |
|---|---|
| `--plan PATH` | Path to a `.plan.json` file to validate |

**Checks performed:**

| Check | Level | Description |
|---|---|---|
| `binary:bash` | PASS/FAIL | bash in PATH |
| `binary:python3` | PASS/FAIL | python3 in PATH |
| `binary:ssh` | PASS/FAIL | ssh in PATH |
| `binary:rsync` | PASS/FAIL | rsync in PATH |
| `binary:find` | PASS/FAIL | find in PATH |
| `binary:sha256sum` | PASS/FAIL | sha256sum in PATH |
| `binary:git` | PASS/WARN | git in PATH (warn if missing; only required for `workspace=git`) |
| `dir:~/.shiftmule` | PASS/WARN | global state dir readable+writable |
| `dir:.shiftmule` | PASS/WARN | project workspace dir |
| `dir:.shiftmule/plans` | PASS/WARN | plans dir |
| `dir:.shiftmule/runs` | PASS/WARN | runs dir |
| `dir:.shiftmule/state` | PASS/WARN | state dir |
| `plan:json` | PASS/FAIL | plan file parses as valid JSON |
| `plan:schema` | PASS/FAIL | required top-level keys present |
| `plan:kind` | PASS/FAIL | `kind == "plan"` |
| `plan:mode` | PASS/FAIL | `mode == "deploy"` |
| `plan:schema_ver` | PASS/FAIL | `schema` is `shiftmule.plan.v2` or `shiftmule.plan.v0.1` |
| `plan:scopes` | PASS/WARN | scopes list present and non-empty |
| `plan:steps` | PASS/WARN | total step count across all scopes |
| `config:schema` | PASS/WARN/FAIL | `.shiftmule/config.ini` schema validation |

**Output format:**

```
[PASS] binary:bash: /bin/bash
[PASS] binary:python3: /usr/bin/python3
[WARN] dir:.shiftmule: does not exist
[FAIL] plan:kind: expected 'plan', got 'notaplan'
```

Exit code: `0` if all checks pass, `1` if any check is FAIL.

---

### `doctor --fleet`

`shiftmule doctor --fleet` also live-probes each configured host over read-only SSH: reachability plus `python3`, `rsync` and `sha256sum`.

## `shiftmule compliance report`

Prints a read-only operational hardening report mapped to selected NIST/CMS control themes. The report includes the existing ShiftMule access-control policy checks plus optional local scanners for Linux OS configuration, web server settings, Java/Tomcat, JavaScript, Node.js, and Angular projects.

This command reports evidence and recommendations; it does not certify a system or prove compliance.

The report includes:

| Finding | Control theme | Description |
|---|---|---|
| `[access]` loaded | AC-3 | Confirms whether an access policy is configured |
| Allowed users/groups | AC-2 | Warns when deploy access is unrestricted |
| Root execution policy | AC-6 | Warns unless `deny_root = true` |
| Remote command policy | CM-5 | Passes when `allow_remote_cmd = false` |
| Runtime/artifact permissions | AC-6 | Confirms directories/files are owner-only by design |
| Linux OS settings | CM-6, SC-7, IA-5, AU-12 | Checks readable SSH, sysctl, fstab, sudo/PAM, audit, and permission evidence |
| Web server settings | SC-8, SC-13, SC-7, AU-12 | Checks Apache/Nginx/Tomcat TLS, header, logging, timeout, token, and TRACE evidence |
| Java/Tomcat settings | AC-3, CM-7, SC-7 | Checks JDWP, JMX, Tomcat shutdown port, manager/default apps, and access logging evidence |
| JS/Node/Angular settings | CM-6, SA-10, SI-10, SC-28 | Checks lockfiles, package manager pinning, lifecycle scripts, npm config, source maps, and risky Angular patterns |

Options:

| Flag | Description |
|---|---|
| `--root PATH` / `--path PATH` | Root path to inspect, default current directory |
| `--scope all|access|linux|os|web|java|javascript|node|angular` | Restrict scanner scope |
| `--profile NAME` | Compliance profile label for the report |
| `--format text|json|markdown` | Output format |
| `--include-passed` / `--no-include-passed` | Include passing findings, or show only gaps |
| `--fail-on never|low|medium|high|critical` | Exit nonzero when a failed finding meets the threshold |
| `--output-dir DIR` | Write `.txt` and `.json` artifacts under a timestamped directory |

Exit code: `0` unless a failed finding meets `--fail-on`. Defaults to `--fail-on high`.

## `shiftmule compliance inventory`

Lists discovered compliance evidence candidates without judging them. This command is read-only and never fails due to hardening findings.

Examples:

```bash
shiftmule compliance inventory --path /srv/myapp
shiftmule compliance inventory --path /srv/myapp --format json
```

## `shiftmule compliance harden-plan`

Generates a non-mutating remediation plan from compliance findings. It prints recommended settings and manual review notes but does not edit files, change permissions, restart services, run `sudo`, install packages, or contact external services.

Examples:

```bash
shiftmule compliance harden-plan --scope linux --path /
shiftmule compliance harden-plan --scope web --path /srv/myapp --format markdown
```
