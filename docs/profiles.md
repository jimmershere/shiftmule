# ShiftMule profiles

Profiles let you override base `.shiftmule/config.ini` settings per environment.

## Use a profile

```bash
shiftmule --profile prod deploy --plan .shiftmule/plans/latest.plan.json
shiftmule --profile staging doctor
```

ShiftMule loads `.shiftmule/profiles/<name>.yaml` and merges it over the base config.

## List profiles

```bash
shiftmule profiles
```

## Create a profile

```bash
shiftmule profile create prod
```

## Profile format

```yaml
shiftmule:
  profile: prod
defaults:
  rsync_opts: -aP
notifications:
  notify_on_success: true
scopes:
  web:
    target_dir: /srv/prod/app
    servers: [prod1, prod2]
```

## Requiring a change id

A profile (or the project config) may require a change id for `--apply`:

```yaml
policy:
  require_change: true
  change_pattern: "^CHG-[0-9]{4,}$"
```

```bash
shiftmule --profile prod run playbooks/baseline.yml --apply                     # refused, exit 64
shiftmule --profile prod run playbooks/baseline.yml --apply --change CHG-10482  # runs, stamped
```

It is off unless you turn it on. Details: [Yard](yard.md#change-stamp).

## Notes

- Top-level maps merge with the base config.
- `scopes` entries merge by scope name.
- Profile validation is included in `shiftmule doctor`.
