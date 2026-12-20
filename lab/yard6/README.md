# yard6

Six containers with their own `sshd`: Oracle Linux 8 and 9, Rocky Linux 9,
Ubuntu 24.04, Debian 12 and Alpine 3.20.

```bash
./lab.sh up
eval "$(./lab.sh env)"
shiftmule yard census
./lab.sh check     # the whole walkthrough, with assertions
./lab.sh down
```

Walkthrough and what the lab does and does not prove:
[docs/lab-yard6.md](../../docs/lab-yard6.md).
