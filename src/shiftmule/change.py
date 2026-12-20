"""Change stamp: tie an apply to a change number, when a project asks for it.

``policy.require_change`` is **off by default**, so the ten-minute start never
grows a ticket field. A project (``.shiftmule/config.yaml`` or ``config.ini``)
or a profile overlay (``.shiftmule/profiles/<name>.yaml``) may turn it on::

    policy:
      require_change: true
      change_pattern: "^CHG-[0-9]{4,}$"

With the gate on, ``run --apply`` and ``exec --apply`` without ``--change ID``
return before any host is touched and before anything is written. Dry runs,
``--assess`` and ``yard census`` are exempt: they do not mutate.

The id is a field on the existing ledger event — not a second ledger.
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from shiftmule.profiles import profiles_dir

POLICY_KEYS = ("require_change", "change_pattern")
# With no pattern configured an id must still be safe to print, to put in a
# file name and to hand to an auditor.
DEFAULT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,63}$")
_BASES = (Path(".shiftmule") / "config.yaml", Path(".shiftmule") / "config.yml", Path(".shiftmule") / "config.ini")


class PolicyError(Exception):
    """The policy could not be read. Callers fail closed on this."""


@dataclass(frozen=True, slots=True)
class ChangePolicy:
    require_change: bool = False
    change_pattern: str | None = None
    source: str = ""           # where the deciding setting came from, for the message


def _from_mapping(raw, where: str) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PolicyError("%s: policy must be a mapping" % where)
    for key in raw:
        if key not in POLICY_KEYS:
            raise PolicyError("%s: unknown policy key %r (allowed: %s)" % (where, key, ", ".join(POLICY_KEYS)))
    out: dict = {}
    if "require_change" in raw:
        if not isinstance(raw["require_change"], bool):
            raise PolicyError("%s: policy.require_change must be true or false" % where)
        out["require_change"] = raw["require_change"]
    if raw.get("change_pattern") is not None:
        pattern = raw["change_pattern"]
        if not isinstance(pattern, str) or not pattern:
            raise PolicyError("%s: policy.change_pattern must be a regular expression in quotes" % where)
        try:
            re.compile(pattern)
        except re.error as exc:
            raise PolicyError("%s: policy.change_pattern is not a valid regular expression: %s" % (where, exc))
        out["change_pattern"] = pattern
    return out


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyError("%s: cannot read: %s" % (path, exc))
    if not isinstance(data, dict):
        raise PolicyError("%s: must contain a mapping" % path)
    return _from_mapping(data.get("policy"), str(path))


def _read_ini(path: Path) -> dict:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error) as exc:
        raise PolicyError("%s: cannot read: %s" % (path, exc))
    if not parser.has_section("policy"):
        return {}
    raw: dict = dict(parser.items("policy"))
    if "require_change" in raw:
        try:
            raw["require_change"] = parser.getboolean("policy", "require_change")
        except ValueError:
            raise PolicyError("%s: [policy] require_change must be true or false" % path)
    return _from_mapping(raw, str(path))


def load_change_policy(profile: str | None = None, root: str | Path = ".") -> ChangePolicy:
    """Project config first, then the profile overlay on top. Raises PolicyError
    when a named profile is missing or a policy is malformed: a gate that cannot
    be read must not read as "off"."""
    root = Path(root)
    merged: dict = {}
    source = ""
    for rel in _BASES:
        path = root / rel
        if path.is_file():
            found = _read_ini(path) if path.suffix == ".ini" else _read_yaml(path)
            if found:
                merged.update(found)
                source = str(rel)
            break
    if profile:
        path = profiles_dir(root) / ("%s.yaml" % profile)
        if not path.is_file():
            raise PolicyError("profile %r not found (%s)" % (profile, path))
        found = _read_yaml(path)
        if found:
            merged.update(found)
            source = "profile %s" % profile
    return ChangePolicy(bool(merged.get("require_change", False)), merged.get("change_pattern"), source)


def change_problem(policy: ChangePolicy, change: str | None, *, mutating: bool) -> str | None:
    """Why this command may not proceed, or None. Never touches a host."""
    if change is not None:
        if policy.change_pattern and not re.fullmatch(policy.change_pattern, change):
            return "change id %r does not match %s (%s)" % (change, policy.change_pattern, policy.source)
        if not DEFAULT_ID_RE.match(change):
            return "change id %r is not usable: letters, digits and . _ : - only, at most 64 characters" % change
    elif mutating and policy.require_change:
        example = " (pattern: %s)" % policy.change_pattern if policy.change_pattern else ""
        return ("this project requires a change id for --apply (policy.require_change, %s). "
                "Re-run with --change ID%s. Nothing was contacted or recorded." % (policy.source, example))
    return None
