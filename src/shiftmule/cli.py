from __future__ import annotations

import argparse
import sys

from . import __version__

from .commands.audit import run_audit
from .commands.ca import DEFAULT_VALIDITY, run_ca
from .commands.compliance import run_compliance
from .commands.db import run_db
from .commands.deploy import run_deploy
from .commands.diag import run_diag
from .commands.diff import run_diff
from .commands.doctor import run_doctor
from .commands.gc import run_gc
from .commands.guided import run_guided
from .commands.history import run_history
from .commands.hooks import run_hooks
from .commands.init import run_init
from .commands.keys import run_keys
from .commands.logs import run_logs
from .commands.scan import run_scan
from .commands.onboard import run_onboard
from .commands.plan import run_plan
from .commands.playbook import run_exec, run_hosts, run_lint, run_ping, run_playbook
from .commands.profiles import run_profile_create, run_profiles
from .commands.pull import run_pull
from .commands.pull_logs import run_pull_logs
from .commands.rollback import run_rollback
from .commands.schedule import run_schedule
from .commands.start import run_start
from .commands.status import run_status
from .commands.ui import run_ui
from .commands.yard import run_census, run_contract, run_platforms

def print_command_reference() -> None:
    print(
        """ShiftMule — agentless deployment and runbooks for Linux fleets.
Check the plan. Run the job. Leave a record.

Usage:
  Playbooks and ad-hoc work (start here — docs/learn.md):
  shiftmule start [--hosts CSV] [--user NAME] [--jump HOST] [--certificate]
  shiftmule ping [PATTERN]
  shiftmule run PLAYBOOK [--apply] [--assess] [--change ID] [--strict-contract] [--limit PATTERN] [--var K=V] [--forks N] [--yes]
  shiftmule lint PLAYBOOK...
  shiftmule hosts [PLAYBOOK]
  shiftmule exec PATTERN [--apply] [--become] -- COMMAND
  shiftmule ca <init|trust|sign|status> [--execute]
  shiftmule yard census [PATTERN] [--forks N]
  shiftmule yard contract PLAYBOOK [--probe] [--strict-contract]
  shiftmule yard platforms

  Deploy control plane:
  shiftmule init [--import PATH] [--force] [--project NAME] [--guided]
  shiftmule doctor [--plan PATH] [--fleet]
  shiftmule keys <ensure|check|copy> [--path PATH] [--hosts CSV] [--hosts-file PATH] [--execute]
  shiftmule onboard --hosts CSV [--hosts-file PATH] [--path PATH] [--execute]
  shiftmule db <doctor|inventory|tools|monitor|diag|backup|report|audit> [options]
  shiftmule compliance <report|inventory|harden-plan> [options]
  shiftmule status
  shiftmule hooks
  shiftmule profiles
  shiftmule profile create NAME
  shiftmule plan [--scope NAME] [--format json] [--stdout] [--ci] [--summary]
  shiftmule deploy (--plan PATH | --latest) [--dry-run] [--scope NAME] [--max-parallel N]
  shiftmule pull [--scope NAME] [--hosts CSV] [--rsync-opts OPTS] [--dry-run]
  shiftmule history [--limit N]
  shiftmule logs RUN_ID
  shiftmule diag [--project NAME] [--hosts CSV] [--diag-type NAME] [--pid PID]
  shiftmule pull-logs [--settings PATH] [--hosts CSV] [--dest DIR]
  shiftmule diff PLAN_A PLAN_B
  shiftmule schedule <add|list|remove|doctor> [options]
  shiftmule rollback RUN_ID [--execute]
  shiftmule gc [--keep N] [--max-age-days D] [--execute]
  shiftmule audit <verify|root|show|prove|emit|pack> [--run-id ID] [--to URL] [--hmac-key-ref REF] [--change ID]
  shiftmule ui semaphore-render --db-host HOST --db-password-ref REF [--key-custody shiftmule|vault|semaphore]
  shiftmule help"""
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shiftmule",
        epilog="Start with: shiftmule start   ·   Docs: docs/learn.md   ·   Formerly Local-81.",
        description="ShiftMule — agentless deployment and runbooks for Linux fleets. Check the plan. Run the job. Leave a record.",
    )
    parser.add_argument("--profile", default=None, help="Apply a profile overlay from .shiftmule/profiles/ when the command supports it.")
    parser.add_argument("--version", action="version", version="shiftmule " + __version__)
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    inv_help = "Inventory file (default: $SHIFTMULE_INVENTORY, ./inventory.yml, .shiftmule/inventory.yml, ~/.config/shiftmule/inventory.yml)."

    start = sub.add_parser("start", help="Scaffold a starter inventory.yml and a first read-only playbook.")
    start.add_argument("--hosts", help="Comma-separated hosts to put in the inventory.")
    start.add_argument("--user", help="Login user on the hosts (default: you).")
    start.add_argument("--jump", help="Reach every host through this jump server ([user@]host[:port]).")
    start.add_argument("--certificate", action="store_true", help="Authenticate with an SSH certificate (see: shiftmule ca).")
    start.add_argument("--dir", dest="directory", default=".", help="Where to write (default: current directory).")

    ping = sub.add_parser("ping", help="Connect to hosts exactly as a playbook would, and explain any failure.")
    ping.add_argument("pattern", nargs="?", default="all", help="Host, group, glob, comma list, or 'all'.")
    ping.add_argument("-i", "--inventory", help=inv_help)
    ping.add_argument("--forks", type=int, default=5)

    run = sub.add_parser("run", help="Run a playbook. DRY RUN unless --apply.")
    run.add_argument("playbook")
    run.add_argument("-i", "--inventory", help=inv_help)
    run.add_argument("--apply", "--execute", dest="apply", action="store_true", help="Actually contact the hosts and execute.")
    run.add_argument("--check", dest="apply", action="store_false", help="Explicit dry run (the default).")
    run.add_argument("--assess", action="store_true",
                     help="Connect read-only and report each resource as compliant or drifted. Changes nothing. Exit 3 on drift.")
    run.add_argument("--limit", "--host", dest="limit", help="Only these hosts (name, group, glob or comma list).")
    run.add_argument("--var", action="append", default=[], metavar="K=V", help="Set or override a variable (repeatable).")
    run.add_argument("--forks", type=int, default=1, help="Hosts to run at once (default 1: readable, in order).")
    run.add_argument("-y", "--yes", action="store_true", help="Never prompt: auto-answer `pause` gates.")
    run.add_argument("-q", "--quiet", action="store_true")
    run.add_argument("--no-record", action="store_true", help="Do not write a run record or ledger entry.")
    run.add_argument("--change", metavar="ID",
                     help="Change id to stamp on the run record and ledger entry (e.g. CHG-10482). "
                          "Required for --apply when policy.require_change is on.")
    run.add_argument("--strict-contract", dest="strict_contract", action="store_true",
                     help="Exit 4 if the playbook's needs: contract skipped any host.")

    lint = sub.add_parser("lint", help="Validate playbooks: structure, hosts and every {{ expression }}.")
    lint.add_argument("playbooks", nargs="+")
    lint.add_argument("-i", "--inventory", help=inv_help)

    hosts_cmd = sub.add_parser("hosts", help="List the hosts a playbook targets (or the whole inventory) and how each is reached.")
    hosts_cmd.add_argument("playbook", nargs="?")
    hosts_cmd.add_argument("-i", "--inventory", help=inv_help)
    hosts_cmd.add_argument("--limit", help="Only these hosts.")
    hosts_cmd.add_argument("--var", action="append", default=[], metavar="K=V")

    exec_cmd = sub.add_parser("exec", help="Run one shell command on many hosts. DRY RUN unless --apply.")
    exec_cmd.add_argument("pattern", help="Host, group, glob, comma list, or 'all'.")
    exec_cmd.add_argument("remote_command", nargs="*", help="-- COMMAND ...")
    exec_cmd.add_argument("-i", "--inventory", help=inv_help)
    exec_cmd.add_argument("--apply", "--execute", dest="apply", action="store_true")
    exec_cmd.add_argument("--become", action="store_true", help="Run under sudo -n.")
    exec_cmd.add_argument("--forks", type=int, default=5)
    exec_cmd.add_argument("--change", metavar="ID",
                          help="Change id; required for --apply when policy.require_change is on. A stamped run is recorded.")

    yard = sub.add_parser("yard", help="Know which hosts can take a playbook: census and contract. Read-only.")
    yard_sub = yard.add_subparsers(dest="yard_command", required=True)
    y_census = yard_sub.add_parser("census", help="Ask every host what it is with one POSIX script. Writes nothing on the host.")
    y_census.add_argument("pattern", nargs="?", default="all", help="Host, group, glob, comma list, or 'all'.")
    y_census.add_argument("-i", "--inventory", help=inv_help)
    y_census.add_argument("--forks", type=int, default=8, help="Hosts to ask at once (default 8).")
    y_census.add_argument("--no-record", action="store_true", help="Print only: keep no postcards and no ledger entry.")
    y_contract = yard_sub.add_parser("contract", help="Show which hosts have every command a playbook's needs: lists.")
    y_contract.add_argument("playbook")
    y_contract.add_argument("-i", "--inventory", help=inv_help)
    y_contract.add_argument("--limit", help="Only these hosts.")
    y_contract.add_argument("--var", action="append", default=[], metavar="K=V")
    y_contract.add_argument("--forks", type=int, default=8)
    y_contract.add_argument("--probe", action="store_true", help="Ask every host now, even if a census postcard from this shift exists.")
    y_contract.add_argument("--max-age", dest="max_age", type=float, default=12.0, metavar="HOURS",
                            help="How old a census postcard may be and still count as this shift (default 12).")
    y_contract.add_argument("--strict-contract", dest="strict_contract", action="store_true",
                            help="Exit 4 if any host is refused.")
    yard_sub.add_parser("platforms", help="What is supported on each kind of host, what is only planned, and where the census put yours.")

    ca = sub.add_parser("ca", help="SSH certificate authority: short-lived certificates instead of scattered keys.")
    ca_sub = ca.add_subparsers(dest="ca_command", required=True)
    for ca_command, ca_help in (
        ("init", "Create the CA keypair on this (control/jump) node."),
        ("trust", "Make hosts trust the CA (sshd drop-in, validated, reversible)."),
        ("sign", "Issue a certificate for a public key."),
        ("status", "Show the CA fingerprint and a certificate's validity."),
    ):
        cp = ca_sub.add_parser(ca_command, help=ca_help)
        cp.add_argument("--ca-dir", help="CA directory (default: ~/.config/shiftmule/ca).")
        if ca_command != "status":
            cp.add_argument("--execute", action="store_true", help="Apply; without it the action is only planned.")
        if ca_command == "init":
            cp.add_argument("--no-passphrase", action="store_true", help="Create the CA key without a passphrase (automation only).")
        if ca_command == "trust":
            cp.add_argument("pattern", nargs="?", default="all")
        if ca_command in ("trust", "sign"):
            cp.add_argument("-i", "--inventory", help=inv_help)
        if ca_command == "sign":
            cp.add_argument("--key", dest="pubkey", help="Public key to certify (default: ~/.ssh/id_ed25519.pub).")
            cp.add_argument("--principals", help="Login users the certificate may be (default: every user in the inventory).")
            cp.add_argument("--validity", default=DEFAULT_VALIDITY, help="ssh-keygen -V interval (default %(default)s; e.g. +1h, +52w).")
            cp.add_argument("--id", dest="identity", help="Identity recorded in the host's auth log (default: you@thishost).")
        if ca_command == "status":
            cp.add_argument("--cert", help="Certificate to inspect (default: ~/.ssh/id_ed25519-cert.pub).")

    init = sub.add_parser("init", help="Create or import a .shiftmule project config.")
    init.add_argument("--import", dest="import_path", default=None)
    init.add_argument("--force", action="store_true")
    init.add_argument("--project", default=None)
    init.add_argument("--guided", action="store_true")

    doctor = sub.add_parser("doctor", help="Check environment and optional plan/config readiness.")
    doctor.add_argument("--plan", default=None)
    doctor.add_argument("--fleet", action="store_true",
                        help="Also live-probe each configured host (read-only SSH: reachability + python3/rsync/sha256sum).")

    keys = sub.add_parser("keys", help="Manage the control node's SSH key and authorize it on hosts.")
    keys_sub = keys.add_subparsers(dest="keys_command", required=True)
    for keys_command, keys_help in (
        ("ensure", "Generate an ed25519 keypair if absent (with --execute) and fix perms."),
        ("check", "Report key presence, permissions, and ssh-agent state."),
        ("copy", "Authorize the key on hosts via ssh-copy-id (planned unless --execute)."),
    ):
        kp = keys_sub.add_parser(keys_command, help=keys_help)
        kp.add_argument("--path", default=None, help="Private key path (default: [ssh].identity_file or ~/.ssh/id_ed25519).")
        if keys_command == "ensure":
            kp.add_argument("--type", dest="key_type", default="ed25519", help="Key type for ssh-keygen.")
            kp.add_argument("--comment", default=None, help="Key comment.")
            kp.add_argument("--execute", action="store_true", help="Actually generate the key.")
        if keys_command == "copy":
            kp.add_argument("--hosts", default=None, help="Comma-separated hosts/IPs.")
            kp.add_argument("--hosts-file", dest="hosts_file", default=None, help="File of hosts, one per line.")
            kp.add_argument("--execute", action="store_true", help="Actually run ssh-copy-id.")

    onboard = sub.add_parser("onboard", help="Bring a fleet to a deployable state: key -> ssh-copy-id -> uptime/tooling sweep.")
    onboard.add_argument("--hosts", default=None, help="Comma-separated hosts/IPs.")
    onboard.add_argument("--hosts-file", dest="hosts_file", default=None, help="File of hosts, one per line.")
    onboard.add_argument("--path", default=None, help="Private key path (default: [ssh].identity_file or ~/.ssh/id_ed25519).")
    onboard.add_argument("--type", dest="key_type", default="ed25519", help="Key type for ssh-keygen.")
    onboard.add_argument("--connect-timeout", dest="connect_timeout", type=int, default=5, help="Per-host SSH connect timeout (seconds).")
    onboard.add_argument("--execute", action="store_true", help="Generate/copy keys; without it, plan + read-only sweep only.")


    db = sub.add_parser("db", help="Run database readiness, diagnostic, backup-plan, and audit helpers.")
    db_sub = db.add_subparsers(dest="db_command", required=True)
    db_help = {
        "doctor": "Validate database target config and tool readiness.",
        "inventory": "List configured database targets and discovered tools.",
        "tools": "Show database tool discovery status.",
        "monitor": "Show monitoring readiness plans.",
        "diag": "Run or plan database diagnostics.",
        "backup": "Plan backups, or execute supported SQLite backups with --execute.",
        "report": "Write database operation reports.",
        "audit": "Show database audit readiness checks.",
    }
    for db_command in ("doctor", "inventory", "tools", "monitor", "diag", "backup", "report", "audit"):
        db_parser = db_sub.add_parser(db_command, help=db_help[db_command])
        db_parser.add_argument("--config", default=None, help="Config file to read; defaults to .shiftmule/config.ini with YAML fallback.")
        db_parser.add_argument("--target", default=None, help="Restrict to one database target name.")
        db_parser.add_argument("--engine", default=None, choices=("oracle19c", "postgres17", "sqlite"), help="Restrict to one database engine.")
        db_parser.add_argument("--output-dir", default=None, help="Artifact root; defaults to .shiftmule/db.")
        db_parser.add_argument("--format", default="text", choices=("text", "json"), help="Terminal output format.")
        db_parser.add_argument("--execute", action="store_true", help="Allow supported state-changing actions.")
        db_parser.add_argument("--quick", action="store_true", help="Skip slower checks where supported.")
        if db_command == "backup":
            db_parser.add_argument("--backup-path", default=None, help="Destination path for executable SQLite backups.")
    compliance = sub.add_parser("compliance", help="Run read-only operational hardening checks and recommendations.")
    compliance_sub = compliance.add_subparsers(dest="compliance_command", required=True)
    compliance_help = {
        "report": "Print compliance findings mapped to selected NIST/CMS control themes.",
        "inventory": "List local evidence candidates without judging them.",
        "harden-plan": "Print manual remediation recommendations without changing files.",
    }
    for compliance_command in ("report", "inventory", "harden-plan"):
        compliance_parser = compliance_sub.add_parser(compliance_command, help=compliance_help[compliance_command])
        compliance_parser.add_argument("--root", default=None, help="Root path to inspect.")
        compliance_parser.add_argument("--path", default=None, help="Alias for --root.")
        compliance_parser.add_argument("--scope", default=None, choices=("all", "access", "linux", "os", "web", "java", "javascript", "node", "angular"), help="Restrict scanner scope.")
        compliance_parser.add_argument("--profile", dest="compliance_profile", default=None, help="Compliance profile label for the report.")
        compliance_parser.add_argument("--format", default="text", choices=("text", "json", "markdown"), help="Output format.")
        compliance_parser.add_argument("--include-passed", action=argparse.BooleanOptionalAction, default=None, help="Include passing findings; use --no-include-passed to show gaps only.")
        compliance_parser.add_argument("--fail-on", default=None, choices=("never", "low", "medium", "high", "critical"), help="Exit nonzero when a failed finding meets this severity.")
        compliance_parser.add_argument("--output-dir", default=None, help="Write artifacts under this directory.")

    sub.add_parser("status", help="Show current and latest deploy run state.")
    sub.add_parser("hooks", help="List supported hook paths and install status.")
    sub.add_parser("profiles", help="List profile overlays.")

    profile = sub.add_parser("profile", help="Manage profile overlays.")
    profile_sub = profile.add_subparsers(dest="profile_command", required=True)
    profile_create = profile_sub.add_parser("create")
    profile_create.add_argument("name")

    plan = sub.add_parser("plan", help="Generate a deployment plan.")
    plan.add_argument("--scope", default=None)
    plan.add_argument("--format", default="json")
    plan.add_argument("--stdout", action="store_true")
    plan.add_argument("--ci", action="store_true")
    plan.add_argument("--summary", action="store_true")

    deploy = sub.add_parser("deploy", help="Execute a deployment plan.")
    deploy_target = deploy.add_mutually_exclusive_group(required=True)
    deploy_target.add_argument("--plan", default=None)
    deploy_target.add_argument("--latest", action="store_true")
    deploy.add_argument("--scope", default=None)
    deploy.add_argument("--max-parallel", type=int, default=1)
    deploy.add_argument("--rollback-on-failure", action="store_true")
    deploy.add_argument("--step-timeout", type=int, default=None)
    deploy.add_argument("--dry-run", action="store_true")
    deploy.add_argument("--fail-fast", dest="fail_fast", action="store_true")
    deploy.add_argument("--no-fail-fast", dest="fail_fast", action="store_false")
    deploy.set_defaults(fail_fast=False)
    deploy.add_argument("--check", action="store_true")
    deploy.add_argument("--allow-drift", action="store_true",
                        help="With --check: report target drift from the plan's desired state as a warning instead of failing.")
    deploy.add_argument("--hosts-file", default=None)
    deploy.add_argument("--parallel", action="store_true")
    deploy.add_argument("--notify", action="store_true")
    deploy.add_argument("--quiet", action="store_true")
    deploy.add_argument("--forks", type=int, default=None,
                        help="Fleet mode: max hosts executing concurrently within a batch (default 5).")
    deploy.add_argument("--serial", default=None,
                        help="Fleet mode: rolling batch size as N or N%% (default: one batch).")
    deploy.add_argument("--max-fail", dest="max_fail", default=None,
                        help="Fleet mode: abort new batches once failures reach N or N%% (default 0 = first failure).")
    deploy.add_argument("--limit", default=None,
                        help="Fleet mode: restrict to hosts matching a glob pattern.")

    pull = sub.add_parser("pull", help="Pull files back from configured remote hosts.")
    pull.add_argument("--scope", default=None)
    pull.add_argument("--hosts", default=None)
    pull.add_argument("--rsync-opts", default=None)
    pull.add_argument("--dry-run", action="store_true")

    history = sub.add_parser("history", help="Show recent deploy runs.")
    history.add_argument("--limit", type=int, default=20)

    pull_logs = sub.add_parser("pull-logs", help="Collect remote application logs.")
    pull_logs.add_argument("--settings", default="./settings.cfg")
    pull_logs.add_argument("--hosts", default=None)
    pull_logs.add_argument("--dest", default=None)
    pull_logs.add_argument("--jboss-path", default=None)
    pull_logs.add_argument("--apache-path", default=None)

    diag = sub.add_parser("diag", help="Plan or run remote diagnostics.")
    diag.add_argument("--project", default=None)
    diag.add_argument("--hosts", default=None)
    diag.add_argument("--diag-type", default="strace")
    diag.add_argument("--pid", default=None)
    diag.add_argument("--duration", default="20s")
    diag.add_argument("--remote-cmd", default=None)
    diag.add_argument("--out-dir", default=None)
    diag.add_argument("--ssh-user", default=None)
    diag.add_argument("--include-disabled", action="store_true")
    diag.add_argument("--dry-run", action="store_true")

    logs = sub.add_parser("logs", help="Show logs for one run.")
    logs.add_argument("run_id")
    logs.add_argument("--host", default=None, help="Show the per-host log for a single fleet host.")

    scan = sub.add_parser("scan", help="Merkle integrity + injection scan for untrusted log data.")
    scan.add_argument("paths", nargs="*", help="Files or directories to scan.")
    scan.add_argument("--manifest-dir", default=None, help="Directory whose integrity manifest to write/verify.")
    scan.add_argument("--write-manifest", action="store_true", help="Write a Merkle integrity manifest over the directory.")
    scan.add_argument("--verify", action="store_true", help="Verify content against an existing integrity manifest.")
    scan.add_argument("--sanitize-to", default=None, help="Write sanitized copies of scanned files under this path.")
    scan.add_argument("--json", dest="as_json", action="store_true", help="Emit a machine-readable JSON report.")
    scan.add_argument("--fail-on", choices=["never", "warn", "high"], default="high",
                      help="Minimum severity that makes the command exit non-zero (default: high).")
    scan.add_argument("--quiet", action="store_true", help="Suppress human-readable output.")

    diff = sub.add_parser("diff", help="Compare two deployment plan files.")
    diff.add_argument("plan_a")
    diff.add_argument("plan_b")

    schedule = sub.add_parser("schedule", help="Render operator-installable systemd timers for recurring shiftmule commands.")
    schedule_sub = schedule.add_subparsers(dest="schedule_command", required=True)
    sched_add = schedule_sub.add_parser("add", help="Define a schedule and render its .service/.timer units.")
    sched_add.add_argument("name", help="Schedule name (lowercase alnum/_/-).")
    sched_add.add_argument("--command", dest="command_str", required=True, help="Command to run, e.g. \"shiftmule deploy --latest --execute\".")
    sched_add.add_argument("--on-calendar", dest="on_calendar", required=True, help="systemd OnCalendar spec, e.g. \"*-*-* 02:00:00\" or \"daily\".")
    sched_add.add_argument("--notify-url", dest="notify_url", default=None, help="Optional http(s) webhook POSTed when the run finishes.")
    sched_add.add_argument("--description", default=None, help="Human description for the unit files.")
    sched_add.add_argument("--working-dir", dest="working_dir", default=None, help="WorkingDirectory for the service unit.")
    schedule_sub.add_parser("list", help="List defined schedules.")
    sched_remove = schedule_sub.add_parser("remove", help="Remove a schedule definition and its rendered units.")
    sched_remove.add_argument("name", help="Schedule name to remove.")
    schedule_sub.add_parser("doctor", help="Validate defined schedules and check systemd/flock availability.")

    rollback = sub.add_parser("rollback", help="Reverse a completed deploy run using its recorded backups.")
    rollback.add_argument("run_id", help="Run ID (exact or prefix) to roll back.")
    rollback.add_argument("--execute", action="store_true", help="Apply the rollback; without it, only show the plan.")

    audit = sub.add_parser("audit", help="Operate on the immutable Merkle audit ledger (verify/prove/root/emit).")
    audit_sub = audit.add_subparsers(dest="audit_command", required=True)
    audit_sub.add_parser("verify", help="Recompute the hash chain + Merkle root and report any tampering.")
    audit_sub.add_parser("root", help="Print the Merkle root, chain head, and entry count.")
    a_show = audit_sub.add_parser("show", help="Print the most recent ledger entries.")
    a_show.add_argument("--limit", type=int, default=10)
    a_prove = audit_sub.add_parser("prove", help="Emit and verify an inclusion proof for one run/entry.")
    a_prove.add_argument("--run-id", dest="run_id", default=None)
    a_prove.add_argument("--seq", type=int, default=None)
    a_emit = audit_sub.add_parser("emit", help="POST a signed receipt (root/head/count) to a collector over HTTPS.")
    a_emit.add_argument("--to", dest="to_url", required=True, help="Collector URL (https).")
    a_emit.add_argument("--dry-run", action="store_true", help="Print the receipt instead of sending it.")
    a_pack = audit_sub.add_parser("pack", help="Write one HTML evidence pack for a change id. No command output, no secrets.")
    a_pack.add_argument("--change", required=True, metavar="ID", help="Change id, as given to run --change.")
    a_pack.add_argument("--out", default=None, metavar="PATH", help="Where to write (default: .shiftmule/audit/packs/ID.html).")
    for ap in (audit_sub.choices["verify"], a_emit):
        ap.add_argument("--hmac-key-ref", dest="hmac_key_ref", default=None,
                        help="Secret reference (env://, delinea://, ...) for the HMAC signing key.")

    ui = sub.add_parser("ui", help="Render config for an external web UI (Semaphore) that fronts the shiftmule CLI.")
    ui_sub = ui.add_subparsers(dest="ui_command", required=True)
    sema = ui_sub.add_parser("semaphore-render", help="Render Semaphore project/template config (PostgreSQL 17, TLS).")
    sema.add_argument("--db-host", dest="db_host", default=None, help="PostgreSQL 17 host for Semaphore's backing store.")
    sema.add_argument("--db-port", dest="db_port", type=int, default=5432)
    sema.add_argument("--db-name", dest="db_name", default="semaphore")
    sema.add_argument("--db-user", dest="db_user", default="semaphore")
    sema.add_argument("--db-sslmode", dest="db_sslmode", default="verify-full",
                      choices=("disable", "require", "verify-ca", "verify-full"))
    sema.add_argument("--db-password-ref", dest="db_password_ref", default=None,
                      help="Secret reference (env://, bao://, delinea://, ...) for the DB password. Never a literal.")
    sema.add_argument("--key-custody", dest="key_custody", default="shiftmule",
                      choices=("shiftmule", "vault", "semaphore"),
                      help="Who holds target SSH creds: shiftmule (default, thin), vault, or semaphore (native KeyStore).")
    sema.add_argument("--accept-key-custody", dest="accept_key_custody", action="store_true",
                      help="Required to use --key-custody semaphore; acknowledges target creds at rest (raises SM-UI-001).")
    sema.add_argument("--shiftmule-bin", dest="shiftmule_bin", default="shiftmule")
    sema.add_argument("--out-dir", dest="out_dir", default=None)
    sema.add_argument("--catalog", dest="catalog", default=None,
                      help="Recipe catalog (YAML) to project into survey-driven templates + dispatchers.")

    n8n = ui_sub.add_parser("n8n-render", help="Render one importable n8n workflow per catalog category.")
    n8n.add_argument("--catalog", dest="catalog", required=True,
                     help="Recipe catalog (YAML) to project into n8n workflows.")
    n8n.add_argument("--out-dir", dest="out_dir", default=None)

    stack = ui_sub.add_parser("stack-render", help="Render a runnable Semaphore+PostgreSQL 17 stack, launcher page, and fleet compose.")
    stack.add_argument("--catalog", dest="catalog", required=True,
                       help="Recipe catalog (YAML) to project into the runnable stack.")
    stack.add_argument("--db-password-ref", dest="db_password_ref", default=None,
                       help="Secret reference for the Semaphore DB password. Never a literal.")
    stack.add_argument("--out-dir", dest="out_dir", default=None)

    gc = sub.add_parser("gc", help="Prune old run directories under .shiftmule/runs/ by count and/or age.")
    gc.add_argument("--keep", type=int, default=None, help="Keep the newest N run directories.")
    gc.add_argument("--max-age-days", dest="max_age_days", type=int, default=None, help="Remove runs older than D days.")
    gc.add_argument("--execute", action="store_true", help="Actually delete; without it, only show what would be removed.")

    return parser


def main() -> int:
    """Entry point. A closed pipe (`shiftmule hosts | head`) ends quietly, like any Unix tool."""
    try:
        return _main()
    except BrokenPipeError:
        import os

        # Point stdout at /dev/null so the interpreter's exit-time flush cannot raise again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141


def _main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "help":
        print_command_reference()
        return 0
    from . import legacy

    legacy.announce_rename(sys.argv[0])
    legacy.adopt_project_dir()
    parser = build_parser()
    argv = sys.argv[1:]
    exec_tail: list[str] = []
    if "--" in argv and "exec" in argv[:argv.index("--")]:
        # `exec PATTERN [flags] -- COMMAND ...`: everything after `--` is the
        # remote command verbatim, so its own flags (df -h) are never parsed here.
        split = argv.index("--")
        argv, exec_tail = argv[:split], argv[split + 1:]
    args = parser.parse_args(argv)
    if args.command == "start":
        return run_start(hosts=args.hosts, user=args.user, jump=args.jump, certificate=args.certificate, directory=args.directory)
    if args.command == "ping":
        return run_ping(args.pattern, inventory=args.inventory, forks=args.forks)
    if args.command == "run":
        return run_playbook(args.playbook, inventory=args.inventory, cli_vars=args.var, limit=args.limit,
                            apply_mode=args.apply, assume_yes=args.yes, forks=args.forks, quiet=args.quiet,
                            record=not args.no_record, assess=args.assess, change=args.change,
                            profile=args.profile, strict_contract=args.strict_contract)
    if args.command == "lint":
        return run_lint(args.playbooks, inventory=args.inventory)
    if args.command == "hosts":
        return run_hosts(args.playbook, inventory=args.inventory, cli_vars=args.var, limit=args.limit)
    if args.command == "exec":
        command = exec_tail or args.remote_command
        return run_exec(args.pattern, command, inventory=args.inventory, become=args.become,
                        apply_mode=args.apply, forks=args.forks, change=args.change, profile=args.profile)
    if args.command == "yard":
        if args.yard_command == "census":
            return run_census(args.pattern, inventory=args.inventory, forks=args.forks, record=not args.no_record)
        if args.yard_command == "platforms":
            return run_platforms()
        return run_contract(args.playbook, inventory=args.inventory, cli_vars=args.var, limit=args.limit,
                            probe=args.probe, strict=args.strict_contract, forks=args.forks, max_age_hours=args.max_age)
    if args.command == "ca":
        return run_ca(args.ca_command, ca_dir=args.ca_dir, pattern=getattr(args, "pattern", "all"),
                      pubkey=getattr(args, "pubkey", None), principals=getattr(args, "principals", None),
                      validity=getattr(args, "validity", DEFAULT_VALIDITY), identity=getattr(args, "identity", None),
                      cert=getattr(args, "cert", None), inventory=getattr(args, "inventory", None),
                      no_passphrase=getattr(args, "no_passphrase", False), execute=getattr(args, "execute", False))
    if args.command == "init":
        if args.guided:
            return run_guided(force=args.force)
        return run_init(import_path=args.import_path, force=args.force, project=args.project)
    if args.command == "doctor":
        return run_doctor(plan=args.plan, profile=args.profile, fleet=args.fleet)
    if args.command == "keys":
        return run_keys(args.keys_command, path=args.path,
                        key_type=getattr(args, "key_type", "ed25519"),
                        comment=getattr(args, "comment", None),
                        hosts=getattr(args, "hosts", None),
                        hosts_file=getattr(args, "hosts_file", None),
                        execute=getattr(args, "execute", False),
                        profile=args.profile)
    if args.command == "onboard":
        return run_onboard(hosts=args.hosts, hosts_file=args.hosts_file, path=args.path,
                           key_type=args.key_type, connect_timeout=args.connect_timeout,
                           execute=args.execute, profile=args.profile)
    if args.command == "db":
        return run_db(args)
    if args.command == "compliance":
        return run_compliance(args)
    if args.command == "status":
        return run_status()
    if args.command == "hooks":
        return run_hooks()
    if args.command == "profiles":
        return run_profiles()
    if args.command == "profile":
        if args.profile_command == "create":
            return run_profile_create(args.name)
    if args.command == "plan":
        return run_plan(only_scope=args.scope, output_format=args.format, print_stdout=args.stdout, ci_mode=args.ci, summary=args.summary)
    if args.command == "deploy":
        return run_deploy(plan=args.plan, use_latest=args.latest, scope=args.scope, max_parallel=args.max_parallel,
                          rollback_on_failure=args.rollback_on_failure, step_timeout=args.step_timeout,
                          fail_fast=args.fail_fast, dry_run=args.dry_run, check=args.check,
                          allow_drift=args.allow_drift,
                          hosts_file=args.hosts_file, parallel=args.parallel, profile=args.profile,
                          notify=args.notify, quiet=args.quiet,
                          forks=args.forks, serial=args.serial, max_fail=args.max_fail, limit=args.limit)
    if args.command == "pull":
        return run_pull(scope=args.scope, hosts=args.hosts, rsync_opts=args.rsync_opts, dry_run=args.dry_run, profile=args.profile)
    if args.command == "history":
        return run_history(limit=args.limit)
    if args.command == "pull-logs":
        return run_pull_logs(settings=args.settings, hosts=args.hosts, dest=args.dest,
                             jboss_path=args.jboss_path, apache_path=args.apache_path)
    if args.command == "diag":
        return run_diag(project=args.project, hosts=args.hosts, diag_type=args.diag_type,
                        pid=args.pid, duration=args.duration, remote_cmd=args.remote_cmd,
                        out_dir=args.out_dir, ssh_user=args.ssh_user,
                        include_disabled=args.include_disabled, dry_run=args.dry_run)
    if args.command == "logs":
        return run_logs(args.run_id, host=args.host)
    if args.command == "scan":
        return run_scan(args.paths, manifest_dir=args.manifest_dir, write_manifest=args.write_manifest,
                        verify=args.verify, sanitize_to=args.sanitize_to, as_json=args.as_json,
                        fail_on=args.fail_on, quiet=args.quiet)
    if args.command == "diff":
        return run_diff(args.plan_a, args.plan_b)
    if args.command == "schedule":
        return run_schedule(args)
    if args.command == "rollback":
        return run_rollback(args.run_id, execute=args.execute)
    if args.command == "audit":
        return run_audit(args.audit_command,
                         run_id=getattr(args, "run_id", None), seq=getattr(args, "seq", None),
                         to_url=getattr(args, "to_url", None), hmac_key_ref=getattr(args, "hmac_key_ref", None),
                         limit=getattr(args, "limit", 10), dry_run=getattr(args, "dry_run", False),
                         change=getattr(args, "change", None), out=getattr(args, "out", None))
    if args.command == "ui":
        return run_ui(
            args.ui_command,
            db_host=getattr(args, "db_host", None),
            db_password_ref=getattr(args, "db_password_ref", None),
            db_port=getattr(args, "db_port", 5432),
            db_name=getattr(args, "db_name", "semaphore"),
            db_user=getattr(args, "db_user", "semaphore"),
            db_sslmode=getattr(args, "db_sslmode", "verify-full"),
            key_custody=getattr(args, "key_custody", "shiftmule"),
            accept_key_custody=getattr(args, "accept_key_custody", False),
            shiftmule_bin=getattr(args, "shiftmule_bin", "shiftmule"),
            out_dir=getattr(args, "out_dir", None),
            catalog=getattr(args, "catalog", None),
        )
    if args.command == "gc":
        return run_gc(keep=args.keep, max_age_days=args.max_age_days, execute=args.execute)
    parser.error(f"unsupported command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
