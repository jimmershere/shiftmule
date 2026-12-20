# Contribute

ShiftMule is MIT licensed and built in the open. Help is welcome when it makes the
tool simpler, tougher, clearer or more useful for real deployment work.

## Ways to help

| You have | Do this |
| --- | --- |
| a bug, or output that confused you | [open a bug report](https://github.com/jimmershere/shiftmule/issues/new?template=bug-report.md) with the exact command and what you expected |
| an opinion after trying it | [leave feedback](https://github.com/jimmershere/shiftmule/issues/new?template=feedback.md) |
| a docs fix | use the edit pencil at the top of any page; it opens the file on GitHub |
| a code change | read the rest of this page, then open a pull request |

For anything larger than a small fix, open an issue first so the approach can be
agreed before you write it.

## Developer setup

Needs Python 3.12 or newer, `ssh`, `rsync` and `bash`.

```bash
git clone https://github.com/jimmershere/shiftmule.git && cd shiftmule
python3 -m venv .venv && source .venv/bin/activate
pip install -U pip
pip install -e '.[dev]'
```

## Check your change

```bash
make test          # compile + baseline shell regression suite
make python-test   # pytest suite
make quality       # compile, security check, lint, format check, pytest
```

CI runs the same three targets on Python 3.12 and 3.13 for every pull request.
`make full-shell-test` also runs the shell tests that are still in progress.

## Code map

| Path | What lives there |
| --- | --- |
| `src/shiftmule/cli.py` | the argparse entry point |
| `src/shiftmule/commands/` | one module per command group |
| `src/shiftmule/playbook/` | playbooks: `template.py` (expressions), `inventory.py` (hosts, groups, jump and certificate routing), `engine.py` (lint and runner), `resources.py` (resource types) |
| `src/shiftmule/yard/` | Yard: `census.sh` + `census.py` (one POSIX script per host, postcards), `contract.py` (`needs:`), `pack.py` (evidence pack). The change gate is `src/shiftmule/change.py` |
| `src/shiftmule/db/` | database readiness, diagnostics and backup helpers |
| `src/shiftmule/compliance/` | read-only hardening scanners |
| `src/shiftmule/legacy.py` | the only module that knows the former name, Local-81 |
| `tests/` | pytest files and shell regression scripts |
| `docs/` | this site |
| `packaging/` | Debian, RPM and zipapp builds |

## Ground rules

- **Stdlib first.** A new runtime dependency needs a one-line justification in the pull request.
- **Dry run is the default.** Anything that changes a host runs only with `--apply` or `--execute`.
- **Secrets are never literals.** Config and plans hold references such as `env://NAME`, never values, and nothing ShiftMule writes may contain one.
- **Files stay readable.** On-disk artifacts are plain text you can grep.
- **Say what a step does.** Steps that are not idempotent or cannot be rolled back are labelled as such.
- **Keep changes focused,** and update tests and docs in the same pull request as the behaviour.

## Working on the docs

The site is built with [MkDocs Material](https://squidfunk.github.io/mkdocs-material/)
from the `docs/` folder and published by GitHub Actions on every merge to `main`.

```bash
pip install -e '.[docs]'
make docs-serve    # live preview at http://127.0.0.1:8000
make docs          # strict build into site/; fails on a broken link
```

When command behaviour changes, review `README.md`, `docs/commands.md`,
`docs/quickstart.md`, `docs/setup-guide.md` and `docs/troubleshooting.md` together.

The clips and screenshots on [See it run](tour.md) are rendered from captured
output in `tools/tour/captures/`. To refresh them, replace a capture (mask real
host and user names first) and run `node tools/tour/render.cjs`; it needs
`playwright-core` and `ffmpeg`.

## What helps maintainers most

- the exact command you ran
- what you expected and what happened
- the relevant config or playbook snippet, with secrets removed
- the smallest example that reproduces it
