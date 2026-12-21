# Resources

A resource is a task that describes a state, not a command. You say what should
be true on the host, and ShiftMule reads the host, changes only what differs, and
reads it again to prove the change took.

```yaml
- name: no root login over SSH
  line:
    path: /etc/ssh/sshd_config
    regexp: "^#?[[:space:]]*PermitRootLogin[[:space:]]"
    line: "PermitRootLogin no"
    validate: "sshd -t -f %s"
  become: true
  controls: ["NIST_SP_800_53:AC-17", "CMS_ARS:AC-17"]
```

Resources sit in the same `tasks:` list as `shell`, `sync` and the other
[playbook](playbooks.md) task types and take the same attributes (`name`, `when`,
`become`, `ignore_errors`, `timeout`).

## Three ways to run one playbook

| Command | Contacts hosts | Changes hosts | Use it to |
| --- | --- | --- | --- |
| `shiftmule run play.yml` | no | no | read what each task would ensure |
| `shiftmule run play.yml --assess` | yes, read-only | no | see what is compliant and what has drifted |
| `shiftmule run play.yml --apply` | yes | only what differs | make it so |

`--assess` exits `0` when every resource is as described, `3` when any has
drifted and `1` when a host failed or was unreachable, so a timer or CI job can
alert on drift. Actions (`shell`, `sync`, `fetch`, `local`, `pause`, `debug`)
describe no state, so `--assess` lists them as not assessed and does not run them.

Both `--assess` and `--apply` write a [run record](audit-ledger.md) with each
task's status and control tags. The record never contains file content or the
reason for a drift; those are printed to the terminal only.

## Resource types

Targets still need only `sshd` and a shell with the standard base utilities.
Nothing is installed on them.

### `file`

Ownership, mode and existence of one path.

| Key | Meaning |
| --- | --- |
| `path` | Required. |
| `state` | `file` or `directory` creates it if missing; `absent` removes it. Omitted: the path must already exist. |
| `owner`, `group` | Names or numeric ids. |
| `mode` | A quoted octal string such as `"0600"`. Unquoted, YAML reads `0600` as the number 384, so lint rejects it. |

`state: absent` removes a file, or a directory only when it is empty. It never
deletes a tree.

### `line`

One line in a text file, such as a setting in `sshd_config` or `login.defs`.

| Key | Meaning |
| --- | --- |
| `path` | Required. |
| `line` | The exact line that must be present. |
| `regexp` | A POSIX extended expression naming the lines this one replaces. Write `[[:space:]]` and `[0-9]`, not `\s` and `\d`. |
| `state` | `present` (default) or `absent`. |
| `create` | `true` creates the file when it is missing. Default `false`. |
| `validate` | A command run against the candidate file before it replaces the real one; `%s` is the candidate. If it fails, nothing changes. |

Every line that matches `regexp` is replaced by a single copy of `line`, at the
position of the first match; with no match the line is appended. The file keeps
its owner and mode. Mind what the pattern matches: `^#?` also takes
commented-out copies of a setting.

### `sysctl`

A kernel parameter, both live and saved for the next boot.

| Key | Meaning |
| --- | --- |
| `name` | Required, for example `net.ipv4.ip_forward`. |
| `value` | Required. |
| `file` | Where it is saved. Default `/etc/sysctl.d/90-shiftmule.conf`. |

It is compliant only when the live value matches **and** the value is saved in
`file`. A different value in a file that sorts later in `/etc/sysctl.d` would
still win at boot; ShiftMule does not look there.

### `service`

A systemd unit. On Solaris and illumos, an SMF service instance.

| Key | Meaning |
| --- | --- |
| `name` | Required. |
| `enabled` | `true` or `false`. |
| `state` | `started` or `stopped`. |

`enabled: false` is satisfied by a unit that is not installed. Lint and the
runner both refuse to stop or disable `ssh`/`sshd`.

On an SMF host `name` must be an FMRI with a colon, such as
`svc:/system/cron:default`, matching exactly one instance. `svcadm enable`
both enables and starts, so `enabled` and `state` must agree when both are
given; `state` alone is a temporary change that lasts until the next boot.
See [Services are FMRIs](unix-plan.md#services-are-fmris).

### `package`

| Key | Meaning |
| --- | --- |
| `name` | One name or a list. |
| `state` | `present` (default) or `absent`. |

Works with `apt-get`, `dnf` or `yum`, whichever the host has, and with IPS
`pkg` on Solaris and illumos. Installing and removing always run under
`sudo -n`. `state: absent` removes packages with `apt-get remove`,
`dnf remove` or `pkg uninstall`; lint notes every one, because dependants can
go with them. IPS never gets to create a boot environment:
[Packages are IPS](unix-plan.md#packages-are-ips).

### `user` and `group`

| `user` key | Meaning |
| --- | --- |
| `name` | Required. |
| `state` | `present` (default), `locked` (present, password locked) or `absent`. |
| `shell` | Login shell, for example `/usr/sbin/nologin`. |
| `min_days`, `max_days`, `warn_days`, `inactive` | Password ageing, in days. |

| `group` key | Meaning |
| --- | --- |
| `name` | Required. |
| `state` | `present` (default) or `absent`. |
| `gid` | Numeric id. |

Lock state and ageing are read from the shadow database, so those tasks need
`become: true`. `state: absent` runs `userdel` and keeps the home directory.
ShiftMule refuses to lock or delete the account it logs in as.

### `mount`

Options on a filesystem that is already mounted and already in `/etc/fstab`.

| Key | Meaning |
| --- | --- |
| `path` | Required. The mount point. |
| `options` | Required. A list, for example `[nodev, nosuid, noexec]`. |

It adds the missing options to the existing fstab entry, keeps a copy in
`/etc/fstab.shiftmule.bak`, and remounts. If the remount fails, fstab is put
back. It never creates a mount or an fstab entry, and never removes an option.

## Control tags

Any task can carry `controls:`, a list of `FRAMEWORK:ID` strings. They are shown
beside the task and stored in the run record, so an assessment run is evidence
you can file against a control.

```yaml
controls: ["NIST_SP_800_53:CM-6", "CMS_ARS:CM-6", "CIS:5.1.20"]
```

ShiftMule does not check that an identifier exists, and a tag is a label, not a
claim: a compliant run shows that the setting was as described at that moment,
not that the control is met.

- **NIST SP 800-53 Rev 5** identifiers are public.
- **CMS ARS 5.1** adopts the NIST Rev 5 control statements and identifiers and
  adds CMS parameters, so `CMS_ARS:CM-6` and `NIST_SP_800_53:CM-6` name the same
  control. ARS 5.1 was published in 2023; check
  [CMS](https://security.cms.gov/policy-guidance/cms-acceptable-risk-safeguards-ars)
  for a newer version before you cite it.
- **CIS Benchmarks** are licensed documents. ShiftMule ships no CIS item
  numbers; add `CIS:<item>` tags from your own copy of the benchmark for your
  operating system.

## A starter baseline

`examples/baselines/linux-cm6-starter.yml` turns the settings that
[`shiftmule compliance report --scope linux`](commands.md) looks for into 22
resource tasks: file permissions, forwarding and redirect sysctls, ASLR, two SSH
settings, password ageing, the audit service, and temporary mounts.

```bash
shiftmule run examples/baselines/linux-cm6-starter.yml --assess --limit web1
```

It is a starting point, not a certification or a complete baseline. Its
password-ageing numbers are placeholders for the values your security plan
approves, and three groups of tasks stay off until you pass a `--var`, because
they can break a working host: IP forwarding (routers and container hosts need
it), mount options, and reloading sshd. Read it before you apply it.

## Limits

- No templates, loops or handlers. A service that must reload after a `line`
  change needs its own `shell` task.
- `service` needs systemd, or SMF on Solaris and illumos. `package` needs apt,
  dnf or yum, or IPS there.
- `sysctl`, `mount`, `user` and `group` are Linux only. On Solaris and illumos
  they stop with a message and change nothing
  ([what works there](unix-plan.md#the-rules-on-solaris-and-illumos)).
- The `dnf` path runs in CI against Oracle Linux 8 and 9 and Rocky Linux 9
  ([Supported systems](platforms.md)). The `yum`-only path and SELinux
  relabelling after `line` and `mount` are covered by unit tests only.
