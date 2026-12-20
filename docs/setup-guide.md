# ShiftMule setup guide

How to set ShiftMule up properly for regular use: where it runs, where its files
live, how access is arranged, and how unattended runs work. For a first try, the
[quickstart](quickstart.md) is shorter.

## The control node

ShiftMule runs on one machine — the **control node** — and reaches every other
host over SSH. Nothing is installed on the hosts.

| Machine | Needs |
| --- | --- |
| Control node | Python 3.12+, `ssh`, `rsync`. Plan-based deploys also need `bash`, `find`, `sha256sum`. |
| Each host | `sshd`, `rsync`, a POSIX shell. `sudo` without a password for tasks that use `become`. Debian family or RHEL family, including Oracle Linux 8 and 9: [Supported systems](platforms.md). A minimal RHEL-family install has no `rsync` until you `dnf install rsync`. |

A jump server (bastion) makes a good control node: it already reaches everything.

## Install

From source:

```bash
git clone https://github.com/jimmershere/shiftmule.git && cd shiftmule
python3 -m venv .venv && .venv/bin/pip install -e .
ln -s "$PWD/.venv/bin/shiftmule" ~/.local/bin/shiftmule
```

Packages (`.deb`, `.rpm`) and a single-file zipapp for networks without `pip`
are built from `packaging/`; see the README there.

## Where things live

| Path | What | Keep in git? |
| --- | --- | --- |
| `inventory.yml` | Hosts, groups, how to reach them | yes |
| `playbooks/*.yml` | Your runbooks | yes |
| `.shiftmule/runs/` | One record per applied run | no |
| `.shiftmule/audit/ledger.jsonl` | Hash-chained audit ledger | no (back it up) |
| `.shiftmule/config.ini` | Plan/deploy configuration, if you use plans | yes |
| `~/.config/shiftmule/inventory.yml` | A personal inventory used from any directory | — |
| `~/.config/shiftmule/ca/` | The SSH certificate authority, if you use one | never |
| `~/.local/state/shiftmule/` | Run records for runs made outside a project | — |

A project is just a directory holding `inventory.yml` and `playbooks/`. Run
`shiftmule` from inside it. `.shiftmule/` is created on the first applied run and is
owner-only (`0700` directories, `0600` files).

## Set up access

Choose one; details for each are in [ssh-access.md](ssh-access.md).

1. **A key** — `shiftmule keys ensure --execute`, then
   `shiftmule keys copy --hosts … --execute`.
2. **A key through a jump server** — add `jump: bastion` to the inventory.
3. **Certificates** — `shiftmule ca init`, `shiftmule ca trust all`,
   `shiftmule ca sign`, each with `--execute`.

Finish with `shiftmule ping all`. Every host should report `reachable`, and
`passwordless sudo: yes` if your playbooks use `become`.

### Passwordless sudo

ShiftMule never types a password. For `become: true` to work, on each host:

```bash
echo 'deploy ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/90-shiftmule-deploy
sudo chmod 0440 /etc/sudoers.d/90-shiftmule-deploy
```

Narrow `ALL` to specific commands where you can. When this is missing, the
failing task prints these lines with the right user name filled in.

### Host keys

Host-key checking is strict by default. Before the first run, on a network you
trust, record each host's key and check the fingerprint against the host itself:

```bash
ssh-keyscan -H web1.example.com >> ~/.ssh/known_hosts
```

## Unattended runs

A scheduled run has no terminal, so:

- pass `--apply --yes` (`--yes` answers `pause` tasks; without it the run refuses);
- add `--quiet` if you only want the exit code;
- use a key, or a certificate signed with a long `--validity` — the default
  16-hour certificate will have expired by the next night.

```bash
shiftmule schedule add nightly-audit \
  --command "shiftmule run playbooks/audit.yml --apply --yes" --on-calendar "*-*-* 03:00:00"
```

`schedule` renders systemd units for you to install; see [scheduling.md](scheduling.md).
The run exits non-zero if any host failed, so the unit shows as failed.

## Using plans as well

Playbooks and plan-based deploys share the same project directory and audit
ledger. To add plans: `shiftmule init --guided`, then follow
[first-deploy-walkthrough.md](first-deploy-walkthrough.md). Guided setup writes
`.shiftmule/config.ini` and a readable `.shiftmule/config.yaml` mirror.

## Checklist

- [ ] `shiftmule hosts` lists every host with the route you expect
- [ ] `shiftmule ping all` reports every host reachable
- [ ] `shiftmule lint playbooks/*.yml` passes
- [ ] a dry run of each playbook has been read
- [ ] `inventory.yml` and `playbooks/` are in git; `.shiftmule/` and the CA are not
