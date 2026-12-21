# Playbooks

A playbook is one YAML file: which hosts, and an ordered list of tasks. New here?
Read [learn.md](learn.md) first.

```bash
shiftmule lint  PLAYBOOK...
shiftmule hosts [PLAYBOOK]
shiftmule run   PLAYBOOK [--apply | --assess] [--limit PATTERN] [--var K=V] [--forks N] [--yes] [--quiet] [--no-record]
shiftmule exec  PATTERN [--apply] [--become] [--forks N] -- COMMAND
shiftmule ping  [PATTERN]
```

## The contract

- **Dry run is the default.** Without `--apply` (alias `--execute`) no socket is
  opened; each task prints the exact `ssh`/`rsync` argv it would run.
- **Agentless.** Targets need `sshd`, `rsync` and a POSIX shell.
- **`become: true` is `sudo -n`.** ShiftMule never types, prompts for or stores a
  sudo password. If passwordless sudo is missing, the error prints the fix.
- **A playbook that does not lint does not run.**
- **Honest counting.** `shell` cannot know whether it changed anything, so it is
  reported as `ran`, not `changed`, unless the task sets `changed_when`. `sync`
  reports `changed` only when rsync actually moved something.
- **One failure stops that host, not the others.** The run exits non-zero if any
  host failed or was unreachable.

## Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Shown in output and the run record. |
| `description` | no | One line printed at the start of a run. |
| `hosts` | yes | An inventory pattern (`all`, `web`, `web*`, `a,b`), or a list mixing patterns and inline hosts. |
| `vars` | no | Variables for `{{ }}` expressions. |
| `tasks` | yes | The ordered task list. |

Unknown keys are errors, at every level.

### Inline hosts

A playbook can carry its own hosts and need no inventory at all:

```yaml
hosts:
  - name: app01
    address: "{{ APP_HOST }}"
    user: deploy
    jump: ops@bastion.example.com      # optional
```

Inline keys: `name`, `address`, `user`, `port`, `jump`, `identity`,
`certificate`, `host_key_checking`. Gaps are filled from the inventory's
`defaults:` when there is one.

## Tasks

Each task has exactly one type, plus optional attributes.

| Type | Does | Notes |
| --- | --- | --- |
| `shell: "cmd"` | Runs a command on the target. | One ssh invocation; `bash -c` (`sh -c` on a host whose census shows no bash). |
| `sync: {src, dest, exclude, delete}` | rsync control node → target. | `delete: true` removes target files absent from the source. Lint flags it every time. A Solaris or illumos host with no rsync is [copied to with tar](unix-plan.md#copy-without-rsync), which never deletes. |
| `fetch: {src, dest}` | rsync target → control node. | `src: stdout:REG` writes a registered task's output to a local file instead. |
| `local: "cmd"` | Runs a command **on the control node**, once per host. | No `become`. For builds, local checks, API calls. |
| `pause: {prompt}` | Asks a human to confirm. | `--yes` auto-approves; without a terminal and without `--yes` it refuses. |
| `debug: "text"` | Prints a message. | |

Eight more types describe a state instead of a command: `file`, `line`,
`sysctl`, `service`, `package`, `user`, `group` and `mount`. They read the host
first and change only what differs, and `--assess` runs them read-only. See
[Resources](resources.md).

| Attribute | Meaning |
| --- | --- |
| `name` | Label in output and the run record. |
| `when` | Expression; the task is skipped when false. |
| `register: NAME` | Stores `{rc, stdout, stderr}` for later tasks on the same host. |
| `become: true` | Run under `sudo -n`. For `sync`, the remote end of rsync runs under sudo (`--rsync-path 'sudo -n rsync'`), so root-owned destinations work. Not allowed on `local`. |
| `ignore_errors: true` | A failure is reported and the host continues. |
| `changed_when` | Expression deciding `changed` vs `ok` for `shell`/`local`. |
| `timeout` | Seconds before the task is killed (rc 124). |
| `controls` | A list of `FRAMEWORK:ID` tags, e.g. `["NIST_SP_800_53:CM-6"]`, shown in output and stored in the run record. See [Resources](resources.md#control-tags). |

## Expressions

`{{ expression }}` is a small, strict language — not Jinja2, and never `eval`:

- names, `.attr`, literals, `and` / `or` / `not`, comparisons, `+ - * // %`,
  `a if cond else b`
- filters: `default(x)`, `bool`, `int`, `string`, `lower`, `upper`, `trim`, `length`
- built-ins: `host.name`, `host.address`, `host.user`, `host.port`,
  `host.groups`, any per-host `vars`, and `now` (UTC timestamp)

Variable precedence, lowest to highest: environment → `vars:` → `--var`.
An undefined variable is an error, never an empty string; mark optional ones
with `| default(...)`. `{% %}` blocks, indexing and unknown filters fail at lint.

## Declaring what a playbook needs

`needs:` is an optional list of commands the playbook relies on:

```yaml
name: baseline
needs: [rsync, sha256sum, systemctl]
hosts: all
```

With it, every run prints a matrix of hosts against commands. A host that
lacks one is skipped and named, the others still run, and the skip is in the
run record. Without it nothing changes. The check is `command -v`; see
[Yard](yard.md#contract).

## Parallel runs

`--forks N` runs up to N hosts at once. Each host's output is printed as one
block when that host finishes, so parallel runs stay readable. A playbook with
a `pause` runs one host at a time unless `--yes` is given.

## Run records

Each `--apply` or `--assess` run writes `.shiftmule/runs/<id>-run/run.json` (owner-only) and
appends a `playbook_run` event to the Merkle [audit ledger](audit-ledger.md), so
`shiftmule history` and `shiftmule audit verify` cover playbooks too. The record
holds task names, statuses, return codes and timings — **never task output**,
which may contain secrets. A run given `--change ID` carries that id, and
`shiftmule audit pack --change ID` turns the records for one change into a
single HTML [evidence pack](yard.md#evidence-pack). Outside a project (no `.shiftmule/` in the current
directory) records go to `$XDG_STATE_HOME/shiftmule` (default
`~/.local/state/shiftmule`). `--no-record` skips it.

## Scheduling

A playbook run is an ordinary command, so [scheduling](scheduling.md) applies:
schedule `shiftmule run PLAYBOOK --apply --yes`. Give scheduled runs a key or a
long-lived certificate; a 16-hour certificate will have expired by 3am.

## Playbooks or plans?

| Use a **playbook** (`run`) when… | Use a **plan** (`plan` / `deploy`) when… |
| --- | --- |
| the work is a sequence of steps: sync, command, check, report | the work is "make these files match", content-addressed |
| you want it readable as a runbook | you want drift detection, convergence and `rollback` |
| it mixes local and remote steps | you want rolling batches with a failure threshold |
