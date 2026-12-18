"""End-to-end over real OpenSSH: a certificate-only login through a jump server.

Starts two throwaway, unprivileged ``sshd`` processes on loopback (a "jump" and a
"target") that accept NO authorized_keys — only certificates from a test CA made
with ``shiftmule ca``. Skipped where ``sshd`` is not installed or a loopback sshd
cannot serve this user (the baseline probe), so it never fails for environmental
reasons; once the baseline passes, every ShiftMule assertion is strict.
"""

from __future__ import annotations

import getpass
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from shiftmule.commands import ca as ca_cmd
from shiftmule.commands import playbook as pb_cmd

SSHD = shutil.which("sshd") or ("/usr/sbin/sshd" if os.path.exists("/usr/sbin/sshd") else None)
pytestmark = pytest.mark.skipif(SSHD is None or not shutil.which("ssh-keygen"), reason="sshd/ssh-keygen not installed")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_sshd(base: Path, name: str, ca_pub: Path) -> tuple[subprocess.Popen, int]:
    port = _free_port()
    host_key = base / f"{name}_host_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)], check=True)
    conf = base / f"{name}_sshd_config"
    conf.write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {host_key}\nPidFile {base / (name + '.pid')}\n"
        f"UsePAM no\nStrictModes no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
        f"AuthorizedKeysFile none\nTrustedUserCAKeys {ca_pub}\nAllowTcpForwarding yes\nLogLevel ERROR\n",
        encoding="utf-8")
    proc = subprocess.Popen([SSHD, "-D", "-e", "-f", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc, port
        time.sleep(0.1)
    proc.kill()
    pytest.skip("throwaway sshd did not start")


@pytest.fixture()
def fleet(tmp_path: Path, monkeypatch):
    user = getpass.getuser()
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("SHIFTMULE_INVENTORY", raising=False)
    monkeypatch.delenv("SHIFTMULE_SSH_INSECURE", raising=False)
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.chdir(tmp_path)
    key, ca_dir, known = tmp_path / "id_ed25519", tmp_path / "ca", tmp_path / "known_hosts"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    assert ca_cmd.run_ca("init", ca_dir=str(ca_dir), no_passphrase=True, execute=True) == 0
    procs = []
    try:
        jump_proc, jump_port = _start_sshd(tmp_path, "jump", ca_dir / "shiftmule_user_ca.pub")
        procs.append(jump_proc)
        target_proc, target_port = _start_sshd(tmp_path, "target", ca_dir / "shiftmule_user_ca.pub")
        procs.append(target_proc)
        for name, port in (("jump", jump_port), ("target", target_port)):
            pub = (tmp_path / f"{name}_host_key.pub").read_text().split()
            with known.open("a") as fh:
                fh.write(f"[127.0.0.1]:{port} {pub[0]} {pub[1]}\n")
        # ShiftMule passes no UserKnownHostsFile of its own; point ssh at the test pins.
        ssh_dir = tmp_path / "home" / ".ssh"
        ssh_dir.mkdir(parents=True)
        (ssh_dir / "config").write_text(f"Host *\n  UserKnownHostsFile {known}\n  GlobalKnownHostsFile /dev/null\n")
        wrapper = tmp_path / "bin" / "ssh"
        wrapper.parent.mkdir()
        wrapper.write_text(f"#!/bin/sh\nexec {shutil.which('ssh')} -F {ssh_dir / 'config'} \"$@\"\n")
        wrapper.chmod(0o755)
        monkeypatch.setenv("PATH", f"{wrapper.parent}{os.pathsep}{os.environ['PATH']}")
        (tmp_path / "inventory.yml").write_text(
            f"defaults: {{user: {user}, identity: {key}, certificate: {key}-cert.pub, jump: jump}}\n"
            f"hosts:\n  jump: {{address: 127.0.0.1, port: {jump_port}, jump: none}}\n"
            f"  target: {{address: 127.0.0.1, port: {target_port}}}\n", encoding="utf-8")
        yield {"user": user, "key": key, "ca_dir": ca_dir, "jump_port": jump_port}
    finally:
        for proc in procs:
            proc.terminate()


def _sign(fleet: dict, validity: str, principals: str | None = None) -> None:
    assert ca_cmd.run_ca("sign", ca_dir=str(fleet["ca_dir"]), pubkey=str(fleet["key"]) + ".pub",
                         validity=validity, principals=principals, execute=True) == 0


def test_certificate_login_through_a_jump_server(fleet: dict, tmp_path: Path, capfd) -> None:
    _sign(fleet, "+5m")
    baseline = subprocess.run(
        ["ssh", "-i", str(fleet["key"]), "-o", f"CertificateFile={fleet['key']}-cert.pub", "-o", "IdentitiesOnly=yes",
         "-o", "BatchMode=yes", "-p", str(fleet["jump_port"]), f"{fleet['user']}@127.0.0.1", "true"],
        capture_output=True, text=True)
    if baseline.returncode != 0:
        pytest.skip("loopback sshd cannot serve this user here: %s" % baseline.stderr.strip()[-200:])

    assert pb_cmd.run_ping("all") == 0
    out = capfd.readouterr().out
    assert "control -> jump -> target" in out and "2 reachable, 0 unreachable" in out

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.txt").write_text("leave a record\n")
    (tmp_path / "play.yml").write_text(
        "name: e2e\nhosts: target\ntasks:\n"
        f"  - name: push\n    sync: {{src: {tmp_path}/src/, dest: {tmp_path}/landed}}\n"
        f"  - name: read\n    shell: cat {tmp_path}/landed/hello.txt\n    register: got\n"
        "  - name: say\n    debug: \"got {{ got.stdout }}\"\n", encoding="utf-8")
    assert pb_cmd.run_playbook("play.yml", apply_mode=True) == 0
    out = capfd.readouterr().out
    assert "got leave a record" in out and "item(s) changed" in out
    assert (tmp_path / "landed" / "hello.txt").read_text() == "leave a record\n"
    assert pb_cmd.run_playbook("play.yml", apply_mode=True) == 0
    assert "already in sync" in capfd.readouterr().out  # second run converges to a no-op

    # An expired certificate is refused by the server and explained by ping.
    _sign(fleet, "-2h:-1h")
    assert pb_cmd.run_ping("target") == 1
    out = capfd.readouterr().out
    assert "EXPIRED" in out and "unreachable" in out

    # A valid certificate for the WRONG principal is refused too.
    _sign(fleet, "+5m", principals="somebody-else")
    assert pb_cmd.run_ping("jump") == 1
    assert "fix: the server refused this key/certificate" in capfd.readouterr().out
