# Learn ShiftMule in ten minutes

<img src="assets/shiftmule-tagline.png" alt="Agentless deployment and runbooks for Linux fleets. Check the plan. Run the job. Leave a record." width="720">

ShiftMule runs your work on other machines over plain SSH. Nothing is installed on
them. You describe the hosts once, write a playbook you can read top to bottom,
and every command shows you what it *would* do before it does anything.

Five ideas cover the whole tool:

| Idea | One line |
| --- | --- |
| **Inventory** | `inventory.yml` names each host once: address, user, how to reach it. |
| **Playbook** | A YAML list of tasks, run in order, on each host. |
| **Dry run first** | Without `--apply` nothing connects. You get the exact commands instead. |
| **ping** | Proves the route and the credentials, and explains any failure. |
| **Run record** | Every applied run is written down and chained into the audit ledger. |

## 1. Start (1 minute)

```bash
shiftmule start --hosts web1.example.com,web2.example.com --user deploy
```

This writes `inventory.yml` and a harmless `playbooks/hello.yml`. It never
overwrites a file that exists.

## 2. Check you can reach the hosts (1 minute)

```bash
shiftmule ping all
```

For each host you see the route, the key or certificate in use, and whether
passwordless `sudo` works. A failure comes with the reason and the fix — for
example *"the server refused this key: authorize it with `shiftmule keys copy`"*.

No key yet? `shiftmule keys ensure --execute`, then
`shiftmule keys copy --hosts web1.example.com --execute`.

## 3. Run the first playbook (2 minutes)

```bash
shiftmule run playbooks/hello.yml            # dry run: prints every command
shiftmule run playbooks/hello.yml --apply    # connects and runs
```

## 4. Write your own (5 minutes)

```yaml
name: web-release
description: Push the build and restart the app.
hosts: web                       # a host, a group, a glob, a comma list, or `all`
vars:
  release: "2026.12"
tasks:
  - name: push the build
    sync: {src: ./dist/, dest: "/srv/app/{{ release }}", exclude: [".git"]}

  - name: confirm before touching the service
    pause: {prompt: "Restart app on {{ host.name }}?"}

  - name: restart
    shell: systemctl restart app
    become: true

  - name: health check
    shell: curl -fsS http://localhost:8080/health
    register: health

  - name: report
    debug: "{{ host.name }}: {{ health.stdout }}"
```

```bash
shiftmule lint playbooks/web-release.yml       # catches typos before any host is touched
shiftmule run  playbooks/web-release.yml --limit web1 --apply    # one host first
shiftmule run  playbooks/web-release.yml --apply --forks 5       # then the rest, 5 at a time
```

The six actions — `shell`, `sync`, `fetch`, `local`, `pause`, `debug` — are
described in [playbooks.md](playbooks.md). Tasks that describe a state instead of
a command (`file`, `line`, `sysctl`, `service`, `package`, `user`, `group`,
`mount`) are in [resources.md](resources.md).

## 5. One-off commands (30 seconds)

```bash
shiftmule exec web --apply -- uptime
shiftmule exec all --apply --become -- systemctl is-active ssh
```

## 6. Jump servers and certificates

Hosts behind a bastion, or short-lived certificates instead of scattered keys,
are two lines of inventory each. See [ssh-access.md](ssh-access.md).

## Cheat sheet

| I want to… | Command |
| --- | --- |
| see my hosts and how each is reached | `shiftmule hosts` |
| find out why a host is unreachable | `shiftmule ping HOST` |
| preview a playbook | `shiftmule run play.yml` |
| run it | `shiftmule run play.yml --apply` |
| run it on one host | `shiftmule run play.yml --apply --limit web1` |
| override a variable | `--var release=2026.13` |
| run without prompts (timers, CI) | `--apply --yes` |
| see past runs | `shiftmule history` |
| prove the run log was not edited | `shiftmule audit verify` |
| check hosts against a baseline without changing them | `shiftmule run play.yml --assess` |

## Coming from Ansible

| Ansible | ShiftMule |
| --- | --- |
| `ansible-playbook play.yml --check` | `shiftmule run play.yml` (dry run is the default) |
| `ansible-playbook play.yml` | `shiftmule run play.yml --apply` |
| `ansible all -m ping` | `shiftmule ping all` (and it tells you *why* on failure) |
| `ansible web -a uptime` | `shiftmule exec web --apply -- uptime` |
| `--limit`, `-e k=v`, `--forks` | `--limit`, `--var k=v`, `--forks` |
| `ansible_ssh_common_args: -o ProxyJump=…` | `jump: bastion` |
| modules, roles, collections, Jinja2 | six actions, eight resource types and `{{ expression }}` |
| Python required on targets | a shell, `rsync` and `sshd` |

What ShiftMule does not have: roles, handlers, loops. If a playbook needs those, it has outgrown this tool — see
[when-to-use-shiftmule.md](when-to-use-shiftmule.md).
