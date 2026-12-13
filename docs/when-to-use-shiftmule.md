# When to use ShiftMule

Use ShiftMule when you want to run work on a handful to a few hundred hosts over
SSH, read exactly what will happen first, and have a record afterwards — without
installing or learning a platform.

## Good fit

- runbooks: sync some files, run commands, check the result, report
- releases over rsync/SSH, with a human confirmation step where it matters
- hosts behind a jump server
- teams that want access to expire by itself (SSH certificates)
- environments where every run must be provable later (audit ledger)
- file deployments that need drift detection, convergence and rollback (plans)
- configuration baselines you must assess and enforce, tagged to NIST 800-53 or
  CMS ARS controls ([resources](resources.md))
- air-gapped networks: one dependency, and a single-file build without `pip`

## Not the best fit

- playbooks that need loops, roles, handlers or templated config files
- hosts that are not reachable by SSH (Windows without OpenSSH, network gear)
- package managers other than apt, dnf and yum (use `shell` for those)
- event-driven or pull-based automation: ShiftMule only pushes, when you run it
- people who never want to touch a shell (a Semaphore front end can be rendered,
  but the CLI is the product)

## Compared with Ansible

| | ShiftMule | Ansible |
| --- | --- | --- |
| Default mode | dry run; `--apply` to execute | execute; `--check` to dry-run |
| On the target | shell, rsync, sshd | Python |
| Surface to learn | six actions and eight resource types | thousands of modules |
| Templating | small strict expressions; undefined is an error | full Jinja2 |
| Unreachable host | `ping` says why and how to fix it | `UNREACHABLE!` and the ssh error |
| Jump server | `jump: bastion` | `ansible_ssh_common_args` |
| Certificates | built in: `shiftmule ca` | bring your own |
| Run record | hash-chained ledger, built in | callback plugins or AWX |
| Read-only compliance check | `--assess`: connects, changes nothing, exits 3 on drift | `--check` (module support varies) |
| Roles, loops, handlers, modules, Windows | no | yes |

If the right-hand column's last row is what you need, use Ansible.

## Decision test

ShiftMule is probably right if all of these are true:

- your hosts speak SSH
- your work reads naturally as a short list of steps
- you would rather read a dry run than trust a tool
- you want low ceremony and files you can grep

<img src="assets/shiftmule-slogan.png" alt="Don't be an @$$. ShiftMule it." width="560">

## First commands to try

```bash
shiftmule start --hosts HOST1,HOST2
shiftmule ping all
shiftmule run playbooks/hello.yml
```

See [learn.md](learn.md).
