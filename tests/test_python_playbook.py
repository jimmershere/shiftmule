"""Playbooks, inventory and SSH routing. Hermetic: ssh/rsync are PATH stubs that
record their argv, so nothing here opens a socket."""

from __future__ import annotations

import json
import os
import stat
import textwrap
from pathlib import Path

import pytest

from shiftmule.commands import ca as ca_cmd
from shiftmule.commands import playbook as pb_cmd
from shiftmule.commands.start import run_start
from shiftmule.playbook.engine import lint_playbook
from shiftmule.playbook.inventory import Inventory, InventoryError, find_inventory, load_inventory, validate
from shiftmule.playbook.template import TemplateError, coerce_scalar, parse_expr, render

INVENTORY = {
    "defaults": {"user": "deploy", "jump": "bastion", "identity": "/keys/id", "certificate": "/keys/id-cert.pub"},
    "hosts": {
        "bastion": {"address": "bastion.example.com", "jump": "none", "port": 2222},
        "web1": {"address": "10.0.0.11", "groups": ["web"]},
        "web2": {"address": "10.0.0.12", "groups": ["web"], "user": "app"},
        "db1": {"jump": "ops@gate.example.com:2200", "vars": {"role": "primary"}},
    },
    "groups": {"data": ["db1"]},
}


@pytest.fixture()
def inv() -> Inventory:
    return Inventory.from_dict(INVENTORY)


@pytest.fixture()
def stubs(tmp_path: Path, monkeypatch) -> Path:
    """Shadow ssh and rsync with recorders. Returns the call log path."""
    calls = tmp_path / "calls.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("ssh", "rsync"):
        script = bindir / tool
        script.write_text(textwrap.dedent(f"""\
            #!/usr/bin/env bash
            printf '{tool} %s\\n' "$*" >> "$SHIFTMULE_CALLS"
            case "$*" in *fail-me*) echo "boom" >&2; exit 3;; esac
            case "$*" in *"-- true") exit 0;; esac
            [ "{tool}" = rsync ] && echo ">f+++++++++ file" || echo "stub-output shiftmule-pong"
            """), encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SHIFTMULE_CALLS", str(calls))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("SHIFTMULE_SSH_INSECURE", raising=False)
    monkeypatch.delenv("SHIFTMULE_SSH_KEY", raising=False)
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    return calls


def write(path: Path, doc: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(doc), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------
def test_render_keeps_native_type_for_a_lone_expression() -> None:
    assert render("{{ flag }}", {"flag": False}) is False
    assert render("n={{ n + 1 }}", {"n": 2}) == "n=3"


def test_default_filter_and_undefined_are_strict() -> None:
    assert render("{{ missing | default('x') }}", {}) == "x"
    with pytest.raises(TemplateError, match="undefined variable 'missing'"):
        render("{{ missing }}", {})


def test_unsupported_syntax_is_an_error_not_an_empty_string() -> None:
    with pytest.raises(TemplateError):
        parse_expr("a | shellquote")
    with pytest.raises(TemplateError):
        parse_expr("a[0]")


def test_coerce_scalar_makes_false_falsy() -> None:
    assert coerce_scalar("false") is False and coerce_scalar("7") == 7 and coerce_scalar("x") == "x"


# ---------------------------------------------------------------------------
# inventory + routing
# ---------------------------------------------------------------------------
def test_defaults_fill_hosts_and_overrides_win(inv: Inventory) -> None:
    assert inv.hosts["web1"].user == "deploy" and inv.hosts["web2"].user == "app"
    assert inv.hosts["web1"].jump == "bastion" and inv.hosts["bastion"].jump is None


def test_select_patterns(inv: Inventory) -> None:
    assert [h.name for h in inv.select("all")] == ["bastion", "web1", "web2", "db1"]
    assert [h.name for h in inv.select("web")] == ["web1", "web2"]
    assert [h.name for h in inv.select("db1,web*")] == ["web1", "web2", "db1"]
    assert [h.name for h in inv.select("data")] == ["db1"]


def test_unknown_pattern_is_an_error_never_an_empty_run(inv: Inventory) -> None:
    with pytest.raises(InventoryError, match="no host or group matches 'wbe'"):
        inv.select("wbe")


def test_direct_host_has_no_proxy(inv: Inventory) -> None:
    opts = inv.ssh_options(inv.hosts["bastion"])
    assert opts[:6] == ["-i", "/keys/id", "-o", "IdentitiesOnly=yes", "-o", "CertificateFile=/keys/id-cert.pub"]
    assert ["-p", "2222"] == opts[6:8]
    assert not any(o.startswith("ProxyCommand") for o in opts)
    assert "StrictHostKeyChecking=yes" in opts and "BatchMode=yes" in opts


def test_jump_carries_the_key_and_certificate_to_the_hop(inv: Inventory) -> None:
    """-J would drop -i/CertificateFile on the hop; the explicit ProxyCommand must not."""
    proxy = [o for o in inv.ssh_options(inv.hosts["web1"]) if o.startswith("ProxyCommand=")]
    assert len(proxy) == 1
    hop = proxy[0]
    assert "-i /keys/id" in hop and "CertificateFile=/keys/id-cert.pub" in hop
    assert hop.endswith("-p 2222 -o BatchMode=yes -o StrictHostKeyChecking=yes -o CheckHostIP=no "
                        "-o ConnectTimeout=10 -W %h:%p deploy@bastion.example.com")
    assert inv.route(inv.hosts["web1"]) == "control -> bastion -> web1"


def test_literal_jump_with_user_and_port(inv: Inventory) -> None:
    hop = inv.jump_host("ops@gate.example.com:2200")
    assert (hop.user, hop.address, hop.port, hop.jump) == ("ops", "gate.example.com", 2200, None)
    assert "ops@gate.example.com" in " ".join(inv.ssh_options(inv.hosts["db1"]))


def test_jump_loop_is_caught() -> None:
    looped = Inventory.from_dict({"hosts": {"a": {"jump": "b"}, "b": {"jump": "a"}}})
    with pytest.raises(InventoryError, match="jump chain deeper"):
        looped.ssh_options(looped.hosts["a"])


def test_insecure_env_relaxes_host_keys_for_enrolment(inv: Inventory, monkeypatch) -> None:
    monkeypatch.setenv("SHIFTMULE_SSH_INSECURE", "1")
    assert "StrictHostKeyChecking=accept-new" in inv.ssh_options(inv.hosts["bastion"])


def test_validate_rejects_unknown_keys_and_bad_groups() -> None:
    problems = validate({"hosts": {"a": {"adress": "x"}}, "groups": {"g": "a", "all": []}, "extra": 1})
    text = "\n".join(problems)
    assert "unknown key 'adress'" in text and "groups.g: must be a list" in text
    assert "'all' is built in" in text and "unknown top-level key 'extra'" in text
    with pytest.raises(InventoryError, match="unknown host 'ghost'"):
        Inventory.from_dict({"hosts": {"a": {}}, "groups": {"g": ["ghost"]}})


def test_inventory_discovery_order(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert find_inventory(start=tmp_path) is None
    assert load_inventory(start=tmp_path).hosts == {}
    write(tmp_path / ".shiftmule/inventory.yml", "hosts: {a: {}}\n")
    assert find_inventory(start=tmp_path).endswith(".shiftmule/inventory.yml")
    write(tmp_path / "inventory.yml", "hosts: {b: {host_key_checking: yes}}\n")
    assert list(load_inventory(start=tmp_path).hosts) == ["b"]
    monkeypatch.setenv("SHIFTMULE_INVENTORY", str(tmp_path / "nope.yml"))
    with pytest.raises(InventoryError, match="no such inventory"):
        load_inventory(start=tmp_path)


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------
def test_lint_accepts_inventory_patterns_and_inline_hosts(inv: Inventory) -> None:
    doc = {"name": "p", "hosts": ["web", {"name": "x", "address": "1.2.3.4"}], "tasks": [{"shell": "true"}]}
    assert lint_playbook(doc, "p.yml", inv)[0] == []
    assert lint_playbook({"name": "p", "hosts": "all", "tasks": [{"shell": "true"}]}, "p.yml", inv)[0] == []


def test_lint_reports_pattern_without_inventory_and_typos(inv: Inventory) -> None:
    doc = {"name": "p", "hosts": "web", "tasks": [{"shell": "true"}]}
    assert "no inventory was found" in lint_playbook(doc, "p.yml", Inventory())[0][0]
    doc["hosts"] = "wbe"
    assert "no host or group matches" in lint_playbook(doc, "p.yml", inv)[0][0]


def test_lint_catches_structure_and_warns_about_delete(inv: Inventory) -> None:
    doc = {"name": "p", "hosts": "all", "bogus": 1, "tasks": [
        {"shell": "a", "sync": {"src": "a", "dest": "b"}},
        {"name": "s", "sync": {"src": "./", "dest": "/srv", "delete": True}},
        {"local": "make", "become": True},
        {"shell": "{{ a | nope }}"},
        {"package": {"name": "x", "state": "absent"}},
    ]}
    problems, notes = lint_playbook(doc, "p.yml", inv)
    text = "\n".join(problems)
    assert "unknown key 'bogus'" in text and "exactly one task type" in text
    assert "local does not support become" in text and "unsupported filter 'nope'" in text
    assert any("state: absent REMOVES packages" in n for n in notes)
    assert any("delete: true removes files" in n for n in notes)


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------
PLAYBOOK = """\
    name: demo
    hosts: web
    vars: {release: r1}
    tasks:
      - name: push
        sync: {src: ./dist/, dest: "/srv/{{ release }}", exclude: [".git"], delete: true}
      - name: restart
        shell: "systemctl restart app-{{ host.name }}"
        become: true
        register: out
      - name: only on web2
        shell: "echo second"
        when: "{{ host.name == 'web2' }}"
      - name: say
        debug: "{{ out.stdout }}"
"""


def test_dry_run_is_the_default_and_opens_no_socket(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    rc = pb_cmd.run_playbook(write(Path("demo.yml"), PLAYBOOK))
    out = capsys.readouterr().out
    assert rc == 0 and not stubs.exists()
    assert "DRY RUN — no host was contacted" in out and "[dry-run] rsync -a" in out
    assert "sudo -n bash -c" in out and "ProxyCommand=ssh" in out
    assert not Path(os.environ["XDG_STATE_HOME"]).exists()  # a dry run leaves no record


def test_apply_runs_every_host_through_the_jump_and_records_the_run(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    rc = pb_cmd.run_playbook(write(Path("demo.yml"), PLAYBOOK), apply_mode=True)
    out = capsys.readouterr().out
    calls = stubs.read_text().splitlines()
    assert rc == 0
    assert sum(1 for c in calls if c.startswith("rsync ")) == 2
    assert all("ProxyCommand=ssh" in c and "CertificateFile=/keys/id-cert.pub" in c for c in calls)
    assert any("app@10.0.0.12 -- sudo -n bash -c 'systemctl restart app-web2'" in c for c in calls)
    assert sum(1 for c in calls if "echo second" in c) == 1
    assert "only on web2 (when is false)" in out and "stub-output" in out
    run_dir = next((Path(os.environ["XDG_STATE_HOME"]) / "shiftmule/.shiftmule/runs").iterdir())
    manifest = json.loads((run_dir / "run.json").read_text())
    assert manifest["kind"] == "playbook_run" and manifest["status"] == "success"
    assert [h["host"] for h in manifest["hosts"]] == ["web1", "web2"]
    assert "stub-output" not in (run_dir / "run.json").read_text()  # task output never at rest
    assert stat.S_IMODE((run_dir / "run.json").stat().st_mode) == 0o600
    ledger = Path(os.environ["XDG_STATE_HOME"]) / "shiftmule/.shiftmule/audit/ledger.jsonl"
    assert json.loads(ledger.read_text().splitlines()[-1])["event"]["kind"] == "playbook_run"


def test_failure_stops_that_host_only_and_fails_the_run(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    path = write(Path("f.yml"), """\
        name: f
        hosts: web
        tasks:
          - name: maybe
            shell: "{{ 'fail-me' if host.name == 'web1' else 'fine' }}"
          - name: after
            shell: "echo after"
    """)
    assert pb_cmd.run_playbook(path, apply_mode=True, forks=2) == 1
    out = capsys.readouterr().out
    calls = stubs.read_text()
    assert calls.count("echo after") == 1 and "maybe failed (rc=3) — stopping this host" in out
    assert "web1             failed" in out and "web2             ok" in out


def test_ignore_errors_limit_and_cli_vars(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    path = write(Path("i.yml"), """\
        name: i
        hosts: all
        tasks:
          - shell: "fail-me"
            ignore_errors: true
          - shell: "echo {{ who }}"
            changed_when: "{{ true }}"
    """)
    assert pb_cmd.run_playbook(path, apply_mode=True, limit="web1", cli_vars=["who=jim"]) == 0
    out = capsys.readouterr().out
    assert "ignore_errors: true, continuing" in out and "changed     changed=1" in out
    assert "echo jim" in stubs.read_text() and "10.0.0.12" not in stubs.read_text()
    assert pb_cmd.run_playbook(path, limit="nobody") == pb_cmd.EX_USAGE


def test_legacy_inline_hosts_need_no_inventory(stubs: Path, capsys) -> None:
    path = write(Path("legacy.yml"), """\
        name: legacy
        hosts:
          - name: q
            address: "{{ QHOST }}"
            user: "{{ QUSER }}"
        tasks:
          - shell: "uptime"
    """)
    assert pb_cmd.run_playbook(path, apply_mode=True, cli_vars=["QHOST=10.9.9.9", "QUSER=jim"], record=False) == 0
    assert "jim@10.9.9.9 -- bash -c uptime" in stubs.read_text()
    assert "ProxyCommand" not in stubs.read_text()


def test_exec_and_hosts(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    assert pb_cmd.run_exec("web", ["uptime", "-p"], apply_mode=True, become=True) == 0
    assert stubs.read_text().count("sudo -n bash -c 'uptime -p'") == 2
    assert pb_cmd.run_exec("web", []) == pb_cmd.EX_USAGE
    assert pb_cmd.run_hosts(None) == 0
    out = capsys.readouterr().out
    assert "control -> bastion -> web1" in out and "certificate" in out


def test_ping_explains_failures(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), "hosts: {good: {}, bad: {address: fail-me}}\n")
    assert pb_cmd.run_ping("all") == 1
    out = capsys.readouterr().out
    assert "1 reachable, 1 unreachable" in out and "try by hand: ssh" in out
    assert "authorize the key" in pb_cmd.hint_for("jim@h: Permission denied (publickey).")
    assert pb_cmd.hint_for("something odd") is None


# ---------------------------------------------------------------------------
# certificates + scaffold
# ---------------------------------------------------------------------------
def test_ca_sign_plans_by_default_and_uses_inventory_users(stubs: Path, tmp_path: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    ca_dir = tmp_path / "ca"
    assert ca_cmd.run_ca("sign", ca_dir=str(ca_dir)) == 1  # no CA yet
    assert ca_cmd.run_ca("init", ca_dir=str(ca_dir), no_passphrase=True) == 0
    assert not ca_dir.exists()  # planned only
    assert ca_cmd.sign_argv(ca_dir / "k", "id.pub", identity="me@box", principals=["app", "deploy"], validity="+1h") == [
        "ssh-keygen", "-s", str(ca_dir / "k"), "-I", "me@box", "-n", "app,deploy", "-V", "+1h", "id.pub"]
    assert ca_cmd.cert_path_for("/k/id_ed25519.pub") == "/k/id_ed25519-cert.pub"


def test_real_ca_roundtrip_with_ssh_keygen(stubs: Path, tmp_path: Path, capsys) -> None:
    import shutil
    import subprocess
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen not installed")
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    ca_dir, key = tmp_path / "ca", tmp_path / "id_ed25519"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    assert ca_cmd.run_ca("init", ca_dir=str(ca_dir), no_passphrase=True, execute=True) == 0
    assert stat.S_IMODE((ca_dir / "shiftmule_user_ca").stat().st_mode) == 0o600
    assert ca_cmd.run_ca("sign", ca_dir=str(ca_dir), pubkey=str(key) + ".pub", validity="+1h", execute=True) == 0
    usable, text = pb_cmd.cert_summary(str(key) + "-cert.pub")
    assert usable and "principals: app, deploy, ops" not in text and "app, deploy" in text
    assert ca_cmd.run_ca("status", ca_dir=str(ca_dir), cert=str(key) + "-cert.pub") == 0
    assert ca_cmd.run_ca("sign", ca_dir=str(ca_dir), pubkey=str(key) + ".pub", validity="-2h:-1h", principals="x", execute=True) == 0
    assert pb_cmd.cert_summary(str(key) + "-cert.pub")[0] is False
    assert ca_cmd.run_ca("trust", ca_dir=str(ca_dir), pattern="web") == 0  # planned: no ssh
    assert not stubs.exists()


def test_start_scaffolds_a_lintable_project_and_never_overwrites(stubs: Path, capsys) -> None:
    assert run_start(hosts="web1.example.com,web2", user="deploy", jump="ops@bastion.example.com", certificate=True) == 0
    inv = load_inventory()
    assert list(inv.hosts) == ["bastion", "web1", "web2"]
    assert inv.hosts["web1"].jump == "bastion" and inv.hosts["bastion"].jump is None
    assert (inv.hosts["bastion"].user, inv.hosts["bastion"].port) == ("ops", None)
    assert inv.hosts["web1"].certificate.endswith("id_ed25519-cert.pub")
    assert pb_cmd.run_lint(["playbooks/hello.yml"]) == 0
    Path("inventory.yml").write_text("hosts: {mine: {}}\n")
    run_start(hosts="other")
    assert Path("inventory.yml").read_text() == "hosts: {mine: {}}\n"


def test_cli_dispatches_run_and_exec(monkeypatch) -> None:
    import shiftmule.cli as cli
    seen: dict = {}
    monkeypatch.setattr(cli, "run_playbook", lambda path, **kw: seen.update(path=path, **kw) or 5)
    monkeypatch.setattr("sys.argv", ["shiftmule", "run", "p.yml", "--apply", "--host", "web1", "--var", "a=1", "--yes"])
    assert cli.main() == 5
    assert seen["apply_mode"] is True and seen["limit"] == "web1" and seen["cli_vars"] == ["a=1"] and seen["assume_yes"]
    monkeypatch.setattr(cli, "run_exec", lambda pattern, command, **kw: seen.update(command=command) or 0)
    monkeypatch.setattr("sys.argv", ["shiftmule", "exec", "all", "--apply", "--", "df", "-h"])
    assert cli.main() == 0 and seen["command"] == ["df", "-h"]


def test_start_keeps_the_jump_servers_own_user_and_port(stubs: Path, capsys) -> None:
    assert run_start(hosts="web1", user="deploy", jump="ops@gate.example.com:2200") == 0
    gate = load_inventory().hosts["gate"]
    assert (gate.user, gate.address, gate.port, gate.jump) == ("ops", "gate.example.com", 2200, None)
    assert load_inventory().hosts["web1"].user == "deploy"


def test_limit_resolves_groups_declared_at_the_top_level_and_all(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    path = write(Path("l.yml"), "name: l\nhosts: all\ntasks:\n  - shell: uptime\n")
    assert pb_cmd.run_playbook(path, apply_mode=True, limit="data", record=False) == 0  # top-level group
    assert "deploy@db1 -- bash -c uptime" in stubs.read_text() and "10.0.0.11" not in stubs.read_text()
    stubs.unlink()
    assert pb_cmd.run_playbook(path, apply_mode=True, limit="all", record=False) == 0
    assert stubs.read_text().count("bash -c uptime") == 4


def test_sync_with_become_runs_the_remote_rsync_under_sudo(stubs: Path, capsys) -> None:
    write(Path("inventory.yml"), json.dumps(INVENTORY))
    path = write(Path("s.yml"), """\
        name: s
        hosts: web1
        tasks:
          - sync: {src: ./etc/, dest: /etc/app}
            become: true
          - sync: {src: ./home/, dest: /home/deploy/app}
    """)
    assert pb_cmd.run_playbook(path) == 0
    out = capsys.readouterr().out
    assert out.count("--rsync-path 'sudo -n rsync'") == 1
    assert pb_cmd.run_playbook(path, apply_mode=True, record=False) == 0
    rsyncs = [c for c in stubs.read_text().splitlines() if c.startswith("rsync ")]
    assert "--rsync-path sudo -n rsync" in rsyncs[0] and "--rsync-path" not in rsyncs[1]
