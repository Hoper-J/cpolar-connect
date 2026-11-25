"""
Tests for doctor.py - diagnostic checks.
"""

import json
import re
import socket
from pathlib import Path

import paramiko
import pytest
import requests
from click.testing import CliRunner

from cpolar_connect import cli as cli_module
from cpolar_connect import doctor as doctor_module
from cpolar_connect.config import ConfigManager
from cpolar_connect.exceptions import (
    NetworkError,
    TunnelError,
    TunnelNameNotFoundError,
    TunnelNotFoundError,
)
from cpolar_connect.i18n import Messages
from cpolar_connect.tunnel import TunnelInfo


@pytest.fixture
def doctor_with_key(monkeypatch, tmp_path: Path, write_private_key):
    """Doctor under a temp home, with a config pointing at a 0o644 key pair."""
    monkeypatch.setenv("CPOLAR_LANG", "en")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    key_path = tmp_path / "id_rsa_cpolar"
    write_private_key(key_path)
    key_path.chmod(0o644)
    (tmp_path / "id_rsa_cpolar.pub").write_text("public key")

    cm = ConfigManager()
    cm.create_config(
        {
            "username": "user@example.com",
            "server_user": "ubuntu",
            "ssh_key_path": str(key_path),
        }
    )
    return doctor_module.Doctor()


def _found(doctor):
    """What the doctor reports, as (name, status, message), in the order of
    the rows it shows."""
    return [(check.name, check.status, check.message) for check in doctor.checks]


def _failed(doctor):
    """...of the checks that found something: warnings and errors."""
    return [found for found in _found(doctor) if found[1] in ("warning", "error")]


def _rows(output):
    """The rows of the results table in what a run printed, as
    {check: (status, details)}; details that take several lines are joined
    by blanks. The borders are box characters, or "|" where the output is
    not taken to show those (as the last_column fixture allows for)."""
    rows, name = {}, None
    for line in output.splitlines():
        if line[:1] not in ("│", "|"):
            continue
        cells = [cell.strip() for cell in re.split("[│|]", line)[1:-1]]
        if len(cells) != 3 or cells[0] == "Check Item":  # the header, in ASCII
            continue
        if cells[0]:
            name = cells[0]
            rows[name] = (cells[1], cells[2])
        elif name is not None:
            status, details = rows[name]
            rows[name] = (status, f"{details} {cells[2]}".strip())
    return rows


def _shown(doctor, capsys):
    """The lines of what the doctor displays, without the blanks around them:
    a command that stands on a line of its own is one of them."""
    doctor.display_results()
    return [line.strip() for line in capsys.readouterr().out.splitlines()]


@pytest.mark.posix_only
@pytest.mark.parametrize("mode", [0o644, 0o640])
def test_check_ssh_key_fails_for_a_key_ssh_would_refuse(
    doctor_with_key, tmp_path, capsys, mode
):
    """ssh ignores a private key that group or others can read, and the
    connect flow stops there. A warning that things "should still work"
    misleads: the finding is the connect flow's own. The chmod that puts it
    right stands below the results on a line of its own, however long the
    path is: in a table cell it would be broken up between the borders."""
    key_path = tmp_path / "id_rsa_cpolar"
    key_path.chmod(mode)

    assert doctor_with_key.check_ssh_key() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("SSH private key", "error")
    assert str(key_path) in message
    assert "chmod" not in message
    assert f"chmod 600 {key_path}" in _shown(doctor_with_key, capsys)


@pytest.mark.posix_only
@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_check_ssh_key_accepts_a_key_only_its_owner_can_read(
    doctor_with_key, tmp_path, mode
):
    """A read-only key (mode 400) is as good as 600 to ssh and to the connect
    flow; "should be 600" was a false alarm."""
    (tmp_path / "id_rsa_cpolar").chmod(mode)

    assert doctor_with_key.check_ssh_key() is True

    assert _failed(doctor_with_key) == []


def test_check_ssh_key_skips_permission_check_on_windows(doctor_with_key, monkeypatch):
    """POSIX permission bits are meaningless on Windows, where the connect
    flow puts the access rights right by itself; nothing to report there."""
    monkeypatch.setattr("platform.system", lambda: "Windows")

    assert doctor_with_key.check_ssh_key() is True

    assert _failed(doctor_with_key) == []


@pytest.mark.parametrize("encoding", ["gbk", "utf-8"])
@pytest.mark.parametrize(
    "alias, verdict",
    [
        ("cpolar-server", "SSH config entry exists"),
        ("lab", "SSH config will be updated on connection"),
    ],
)
def test_ssh_config_with_chinese_comments_is_read_in_any_encoding(
    doctor_with_key, tmp_path, encoding, alias, verdict
):
    """~/.ssh/config is the user's file: saved as GBK by an older Windows
    editor, or as UTF-8 on a machine whose own encoding is another (a Chinese
    Windows). The connect flow reads either; a doctor that stops at the first
    Chinese comment reports an error where there is none."""
    ssh_config = tmp_path / ".ssh" / "config"
    ssh_config.parent.mkdir()
    # This comment decodes in neither direction: not as UTF-8 when saved as
    # GBK, and not as GBK (cp936) or cp1252 when saved as UTF-8
    ssh_config.write_bytes(
        f"# 学校 GPU 服务器\nHost {alias}\n\tHostName 10.0.0.2\n".encode(encoding)
    )

    assert doctor_with_key.check_ssh_config() is True

    assert _found(doctor_with_key) == [("SSH config", "ok", verdict)]


def test_doctor_warns_env_password_with_multiple_accounts(doctor_with_key, monkeypatch):
    from cpolar_connect.config import ConfigManager

    ConfigManager(account="second").create_config(
        {
            "username": "b@e.com",
            "server_user": "u",
            "ssh_host_alias": "cpolar-second",
        }
    )
    monkeypatch.setenv("CPOLAR_PASSWORD", "x")

    assert doctor_with_key.check_password() is True  # there is a password

    # One row for the check: where the password is from, and what to know
    assert _found(doctor_with_key) == [
        (
            "Password storage",
            "warning",
            "The password comes from CPOLAR_PASSWORD, which applies to ALL"
            " accounts: unset it if the accounts use different passwords",
        )
    ]


@pytest.mark.parametrize(
    "unusable, reason",
    [
        ("passphrase", "passphrase-protected"),
        ("pkcs8 passphrase", "passphrase-protected"),
        ("garbage", "not a usable SSH private key"),
    ],
)
def test_check_ssh_key_fails_for_a_key_connect_cannot_load(
    doctor_with_key, tmp_path, write_private_key, unusable, reason
):
    """Connecting hard-fails on such a key; "SSH key exists: OK" would mislead."""
    key_path = tmp_path / "id_rsa_cpolar"
    if unusable == "garbage":
        key_path.write_text("not a key")
    else:
        write_private_key(key_path, passphrase=b"pw", pkcs8="pkcs8" in unusable)

    assert doctor_with_key.check_ssh_key() is False
    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("SSH private key", "error")
    assert reason in message


class FakeAuth:
    logouts = 0  # reset by the tests that count them

    def __init__(self, config_manager=None, base_url=None):
        pass

    def login(self, username=None, password=None):
        return object()

    def logout(self):
        FakeAuth.logouts += 1


def _doctor_with_tunnel_lookup(doctor, monkeypatch, lookup, dns_error=None):
    """Run the cpolar check with tunnel discovery replaced by lookup().

    The tunnel's host name resolves on this network, unless dns_error is
    what the resolver raises instead.
    """

    def getaddrinfo(host, *args, **kwargs):
        if dns_error is not None:
            raise dns_error
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.7", 0))]

    monkeypatch.setattr(doctor_module.socket, "getaddrinfo", getaddrinfo)

    class FakeTunnelManager:
        def __init__(self, session, base_url=None):
            pass

        def get_tunnel_info(self, tunnel_name=None):
            return lookup()

    monkeypatch.setattr(doctor_module, "CpolarAuth", FakeAuth)
    monkeypatch.setattr(doctor_module, "TunnelManager", FakeTunnelManager)
    doctor.config_manager.set_password("user@example.com", "pw")
    doctor.check_cpolar_auth()
    return _failed(doctor)


def _tunnel(name, others):
    return TunnelInfo(
        url="tcp://1.tcp.cpolar.top:12345",
        hostname="1.tcp.cpolar.top",
        port=12345,
        name=name,
        other_candidates=others,
    )


def test_ambiguous_tunnel_is_a_selection_warning_not_a_down_tunnel(
    doctor_with_key, monkeypatch, capsys
):
    """Several SSH tunnels on one cpolar account: advise tunnel.name, not cpolar.
    Connecting works, so it stays a warning."""
    failed = _doctor_with_tunnel_lookup(
        doctor_with_key, monkeypatch, lambda: _tunnel("default", ["ssh"])
    )

    ((name, level, message),) = failed
    assert (name, level) == ("Tunnel selection", "warning")
    assert "'default'" in message and "ssh" in message
    # What to do stands below the results, the command on a line of its own
    assert "cpolar-connect" not in message
    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config set tunnel.name <tunnel name>" in shown
    assert "systemctl" not in "\n".join(shown)


def test_same_named_tunnels_are_reported(doctor_with_key, monkeypatch):
    failed = _doctor_with_tunnel_lookup(
        doctor_with_key, monkeypatch, lambda: _tunnel("ssh", ["ssh"])
    )

    ((name, level, message),) = failed
    assert (name, level) == ("Tunnel selection", "warning")
    assert "2 tunnels are named 'ssh'" in message
    # tunnel.name cannot settle this one: the advice is to rename a tunnel
    advice = "\n".join(doctor_with_key._recommendations())
    assert "different name" in advice
    assert "config set tunnel.name" not in advice


def test_wrong_tunnel_name_is_not_reported_as_cpolar_down_only(
    doctor_with_key, monkeypatch
):
    """Other tunnels are online: suggest fixing tunnel.name, then the server."""

    def not_found():
        raise TunnelNameNotFoundError("No online TCP tunnel named 'winpc'. Online: ssh")

    failed = _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, not_found)

    ((name, level, message),) = failed
    # Connecting stops there: an error, not a warning that "should still work"
    assert (name, level) == ("Tunnel status", "error")
    assert "Online: ssh" in message
    advice = "\n".join(doctor_with_key._recommendations())
    assert "cpolar-connect -a default config set tunnel.name" in advice
    assert "systemctl start cpolar" in advice


def test_no_tunnel_online_is_an_error(doctor_with_key, monkeypatch):
    """There is nothing to connect to. Reported as a warning it came with
    "should still work" and exit status 0."""

    def offline():
        raise TunnelNotFoundError("No active tunnel found")

    failed = _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, offline)

    ((name, level, message),) = failed
    assert (name, level) == ("Tunnel status", "error")
    assert "cpolar" not in message.lower()  # what to do is said below
    advice = "\n".join(doctor_with_key._recommendations())
    assert "systemctl start cpolar" in advice


def test_network_failure_while_logging_in_is_not_blamed_on_the_credentials(
    doctor_with_key, monkeypatch
):
    class Unreachable(FakeAuth):
        def login(self, username=None, password=None):
            raise NetworkError("Network error: timed out")

    monkeypatch.setattr(doctor_module, "CpolarAuth", Unreachable)
    doctor_with_key.config_manager.set_password("user@example.com", "pw")

    assert doctor_with_key.check_cpolar_auth() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Cpolar authentication", "error")
    advice = "\n".join(doctor_with_key._recommendations())
    assert "ping dashboard.cpolar.com" in advice
    assert "username and password" not in advice


@pytest.mark.parametrize(
    "system, for_this_session",
    [
        ("Linux", ["export CPOLAR_PASSWORD=your_password"]),
        (
            "Windows",
            [
                '$env:CPOLAR_PASSWORD = "your_password"',
                "set CPOLAR_PASSWORD=your_password",
            ],
        ),
    ],
)
def test_missing_password_is_an_error_with_the_ways_to_provide_one(
    doctor_with_key, monkeypatch, capsys, system, for_this_session
):
    """Without a cpolar password the connect flow stops at its first step;
    "should still work" was wrong. Every command stands on a line of its own
    with nothing before or after it: `set` in cmd takes a trailing comment
    for part of the value, and PowerShell sets a variable in another way."""
    monkeypatch.setattr("platform.system", lambda: system)

    assert doctor_with_key.check_password() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Password storage", "error")
    assert "cpolar-connect" not in message
    shown = _shown(doctor_with_key, capsys)
    # The password alone is what is missing: not the whole of `init` again
    assert "cpolar-connect -a default config set-password" in shown
    assert "cpolar-connect -a default init" not in shown
    for command in for_this_session:
        assert command in shown


def _network_check(doctor, monkeypatch, answer):
    """Run the network check with answer(url) in place of the request; the
    addresses that were asked."""
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        return answer(url)

    monkeypatch.setattr(doctor_module.requests, "get", get)
    doctor.check_network()
    return asked


def test_network_check_asks_the_dashboard_the_account_logs_in_to(
    doctor_with_key, monkeypatch
):
    """Login and tunnel lookup go to cpolar.base_url. That another site of
    cpolar's answers says nothing about them, and when it does not answer
    while the dashboard does, nothing is wrong."""
    doctor_with_key.config_manager.set("cpolar.base_url", "https://dash.example.net")

    asked = _network_check(doctor_with_key, monkeypatch, lambda url: _Page())

    assert asked == ["https://dash.example.net"]
    assert _failed(doctor_with_key) == []


@pytest.mark.parametrize(
    "system, curl",
    [
        ("Linux", "curl -I https://dash.example.net"),
        ("Windows", "curl.exe -I https://dash.example.net"),
    ],
)
def test_dashboard_that_cannot_be_reached_is_an_error_with_commands_for_its_address(
    doctor_with_key, monkeypatch, capsys, system, curl
):
    """What to try names the address that failed: a command that gets an
    answer from another one proves nothing. Commands only, each to be run as
    it stands (in Windows PowerShell `curl` is another command, `curl.exe`
    is curl)."""
    monkeypatch.setattr("platform.system", lambda: system)
    doctor_with_key.config_manager.set("cpolar.base_url", "https://dash.example.net")

    def unreachable(url):
        raise requests.exceptions.ConnectionError("connection refused")

    _network_check(doctor_with_key, monkeypatch, unreachable)

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Network connectivity", "error")
    assert "connection refused" in message
    ((_text, commands),) = doctor_with_key.advice
    assert commands == [curl, "ping dash.example.net"]
    assert curl in _shown(doctor_with_key, capsys)


def test_dashboard_that_does_not_answer_in_time_is_named(doctor_with_key, monkeypatch):
    """The finding says which address did not answer. What to do about it is
    the advice below the table, not a part of the finding."""

    def silent(url):
        raise requests.exceptions.Timeout()

    _network_check(doctor_with_key, monkeypatch, silent)

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Network connectivity", "error")
    assert message == "No answer from https://dashboard.cpolar.com within 5 seconds"
    assert doctor_with_key.advice


def test_dashboard_that_answers_with_an_error_status_was_reached(
    doctor_with_key, monkeypatch
):
    """The network is in order then, whatever the login will make of it: a
    warning that names the address and the status."""

    class Unavailable:
        status_code = 503

    _network_check(doctor_with_key, monkeypatch, lambda url: Unavailable())

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Network connectivity", "warning")
    assert message == "https://dashboard.cpolar.com answered with HTTP status 503"


def test_password_file_that_cannot_be_read_is_not_called_a_missing_password(
    doctor_with_key, capsys
):
    """A password is stored. What stands in the way is the file: the finding
    names it and says why, in the connect flow's words, and storing the
    password again is what puts it right."""
    config_manager = doctor_with_key.config_manager
    config_manager.set_password("user@example.com", "pw")
    # No text: unreadable on every system, as a file without read permission
    config_manager.password_file.write_bytes(b"\xff\xfe\xfa")

    assert doctor_with_key.check_password() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Password storage", "error")
    assert message.startswith(
        f"Cannot read the password file {config_manager.password_file}: "
    )
    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config set-password" in shown


@pytest.mark.parametrize(
    "system, command",
    [
        ("Windows", "Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0"),
        ("Linux", None),
    ],
)
def test_missing_ssh_command_is_an_error(
    doctor_with_key, monkeypatch, capsys, system, command
):
    """The connect flow ends by running `ssh`, and so does `ssh <alias>`
    afterwards: without it nothing works, whatever else is in order."""
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr(doctor_module.shutil, "which", lambda name: None)

    assert doctor_with_key.check_ssh_command() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("SSH command", "error")
    shown = _shown(doctor_with_key, capsys)
    assert any("OpenSSH client" in line for line in shown)
    if command:
        assert command in shown


def test_all_checks_passing_promises_nothing_that_was_not_checked(
    doctor_with_key, monkeypatch, capsys
):
    """Without the SSH test (no tunnel to try it on, say) a tunnel that
    leads nowhere, a changed host key or a key the server does not know yet
    all go unnoticed: "Ready to connect" would say more than was found out."""
    doctor_with_key.add_check("config", "ok", "Configuration is valid")
    monkeypatch.setenv("COLUMNS", "120")  # the summary on one line

    shown = "\n".join(_shown(doctor_with_key, capsys))

    assert "All checks passed" in shown
    assert "Ready to connect" not in shown
    assert "SSH connection to the server itself was not tested" in shown


# --- The SSH connection itself -------------------------------------------------
# Made for real, against servers on the loopback interface (see conftest).


def _own_key(tmp_path):
    """The account's key, as the server has to know it to accept it."""
    key_path = tmp_path / "id_rsa_cpolar"
    key_path.chmod(0o600)  # the fixture leaves it readable for other tests
    return paramiko.Ed25519Key.from_private_key_file(str(key_path))


def _ssh_test(doctor, port):
    """Run the doctor's SSH test on a tunnel that leads to that port; what it
    reports as {check: (status, message)}."""
    tunnel = TunnelInfo(
        url=f"tcp://127.0.0.1:{port}", hostname="127.0.0.1", port=port, name="ssh"
    )
    result = doctor.check_ssh_server(tunnel)
    rows = {name: (status, message) for name, status, message in _found(doctor)}
    return result, rows


def _record_host_key(doctor, key):
    known_hosts = doctor.config_manager.known_hosts_file
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.write_text(f"cpolar-server {key.get_name()} {key.get_base64()}\n")


def test_ssh_test_finds_a_server_that_takes_the_key(
    doctor_with_key, tmp_path, ssh_server, monkeypatch, capsys
):
    """Login, tunnel and name resolution say nothing about the server behind
    the tunnel. The doctor makes the connect flow's own test, and only then
    says that connecting will work."""
    host_key = paramiko.RSAKey.generate(1024)
    _record_host_key(doctor_with_key, host_key)
    port, _server = ssh_server([host_key], authorized_keys=[_own_key(tmp_path)])
    monkeypatch.setenv("COLUMNS", "120")

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is True
    assert rows == {
        "SSH server": ("ok", "Reached; its host key is the one on record"),
        "Key login": ("ok", "The server accepts this machine's key"),
    }
    assert "Ready to connect" in "\n".join(_shown(doctor_with_key, capsys))


def test_ssh_test_records_no_host_key(doctor_with_key, tmp_path, ssh_server):
    """A diagnosis looks and changes nothing: whether to trust a server that
    is not on record yet is settled by the first connection."""
    port, _server = ssh_server(
        [paramiko.RSAKey.generate(1024)], authorized_keys=[_own_key(tmp_path)]
    )

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is True
    status, message = rows["SSH server"]
    assert status == "ok" and "not on record yet" in message
    assert not doctor_with_key.config_manager.known_hosts_file.exists()


def _another_key_of_the_users(tmp_path, write_private_key):
    """A key that is not the account's, where ssh looks by itself:
    ~/.ssh/id_ed25519."""
    path = tmp_path / ".ssh" / "id_ed25519"
    path.parent.mkdir(exist_ok=True)
    write_private_key(path)
    return paramiko.Ed25519Key.from_private_key_file(str(path))


def test_first_connection_that_asks_for_the_server_password_is_announced(
    doctor_with_key, tmp_path, ssh_server, capsys
):
    """The server does not know the account's key yet, and takes passwords.
    Not an error: connecting installs the key. But the user should know
    that the first connection asks for a password, and for which one."""
    _own_key(tmp_path)
    port, server = ssh_server([paramiko.RSAKey.generate(1024)])  # passwords only

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    assert rows["SSH server"][0] == "ok"
    assert rows["Key login"] == (
        "warning",
        "The server does not accept this account's key yet. It takes passwords:"
        " the first connection asks for the password of 'ubuntu' on the server"
        " to install the key",
    )
    assert "cpolar-connect -a default" in _shown(doctor_with_key, capsys)
    # Found out by asking: no password was tried, and nothing was recorded
    assert server.passwords == []
    assert not doctor_with_key.config_manager.known_hosts_file.exists()
    # The test, the keys the user has, the question: two more connections
    assert server.connections == 3


def test_first_connection_by_way_of_another_key_is_announced(
    doctor_with_key, tmp_path, ssh_server, write_private_key, capsys
):
    """The server knows another key on this machine: connecting installs the
    account's key without a question."""
    _own_key(tmp_path)
    known = _another_key_of_the_users(tmp_path, write_private_key)
    port, server = ssh_server(
        [paramiko.RSAKey.generate(1024)], accept_commands=True, authorized_keys=[known]
    )

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    status, message = rows["Key login"]
    assert status == "warning"
    assert "Another key on this machine logs in" in message
    assert "cpolar-connect -a default" in _shown(doctor_with_key, capsys)
    # It logged in to find that out, and did nothing there
    assert server.commands == []
    assert server.connections == 2


def test_key_that_no_first_connection_can_install_is_an_error(
    doctor_with_key, tmp_path, ssh_server, capsys
):
    """Typical for cloud servers: password logins are switched off, and the
    server knows no key on this machine. Connecting would generate a key and
    then fail. Said here, with the two ways out."""
    _own_key(tmp_path)
    public_key = tmp_path / "id_rsa_cpolar.pub"
    port, server = ssh_server([paramiko.RSAKey.generate(1024)], offers="publickey")

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    assert rows["SSH server"][0] == "ok"  # the server is there
    status, message = rows["Key login"]
    assert status == "error"
    assert "a first connection cannot install it" in message
    assert "(it offers: publickey)" in message
    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config set ssh.key_path <private key>" in shown
    by_hand = [line for line in shown if "authorized_keys file of 'ubuntu'" in line]
    assert len(by_hand) == 1 and f"the line in {public_key} " in by_hand[0]
    # Connecting is not what puts this right
    assert "cpolar-connect -a default" not in shown


def test_public_key_to_install_by_hand_may_not_exist_yet(
    doctor_with_key, tmp_path, ssh_server, capsys
):
    """Before the first connection there may be no .pub file to point at:
    a first connection attempt writes it, before it fails."""
    _own_key(tmp_path)
    public_key = tmp_path / "id_rsa_cpolar.pub"
    public_key.unlink()
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)], offers="publickey")

    _ssh_test(doctor_with_key, port)

    shown = _shown(doctor_with_key, capsys)
    by_hand = [line for line in shown if "authorized_keys file of 'ubuntu'" in line]
    assert len(by_hand) == 1
    assert f"{public_key} does not exist yet" in by_hand[0]
    assert "cpolar-connect -a default" in shown  # what creates it


def test_server_that_goes_away_between_the_questions_is_not_a_finding_about_keys(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """Whatever ends the diagnosis of the server ends it under "SSH server",
    in the connect flow's words; the login then has nothing to go by."""
    from cpolar_connect.exceptions import ServerUnreachableError

    _own_key(tmp_path)
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)])

    def gone(self, hostname, port, timeout=10, record_host_key=True):
        raise ServerUnreachableError(f"Cannot reach the SSH service at {hostname}")

    monkeypatch.setattr(doctor_module.SSHManager, "login_methods", gone)

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    assert rows == {
        "SSH server": ("error", "Cannot reach the SSH service at 127.0.0.1")
    }


def test_ssh_test_refuses_a_server_with_another_host_key(
    doctor_with_key, tmp_path, ssh_server, capsys
):
    """Possibly someone in between: an error, never played down. What to do
    names the harmless causes, each with its command on a line of its own."""
    _record_host_key(doctor_with_key, paramiko.RSAKey.generate(1024))
    port, _server = ssh_server(
        [paramiko.RSAKey.generate(1024)], authorized_keys=[_own_key(tmp_path)]
    )
    before = doctor_with_key.config_manager.known_hosts_file.read_text()

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    status, message = rows["SSH server"]
    assert status == "error"
    assert "host key has changed" in message
    assert "Key login" not in rows
    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config clear-hostkey" in shown
    # The account takes whatever tunnel comes first: it may be another machine
    assert "cpolar-connect -a default config set tunnel.name <tunnel name>" in shown
    assert doctor_with_key.config_manager.known_hosts_file.read_text() == before


def test_changed_host_key_with_a_pinned_tunnel_does_not_suggest_pinning_it(
    doctor_with_key, tmp_path, ssh_server, capsys
):
    doctor_with_key.config_manager.set("tunnel.name", "ssh")
    _record_host_key(doctor_with_key, paramiko.RSAKey.generate(1024))
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)])
    _own_key(tmp_path)

    _ssh_test(doctor_with_key, port)

    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config clear-hostkey" in shown
    assert not any("config set tunnel.name" in line for line in shown)


def test_ssh_test_finds_a_tunnel_that_leads_nowhere(doctor_with_key, tmp_path):
    """The dashboard lists a tunnel for a while after it has died."""
    _own_key(tmp_path)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()  # nothing listens there any more

    result, rows = _ssh_test(doctor_with_key, port)

    assert result is False
    status, message = rows["SSH server"]
    assert status == "error"
    assert f"Cannot reach the SSH service at 127.0.0.1:{port}" in message


class _Dashboard:
    """Cpolar login and tunnel discovery for a whole run of the doctor."""

    port = None

    def __init__(self, *args, **kwargs):
        pass

    def login(self, username=None, password=None):
        return object()

    def logout(self):
        pass

    def get_tunnel_info(self, tunnel_name=None):
        return TunnelInfo(
            url=f"tcp://127.0.0.1:{self.port}",
            hostname="127.0.0.1",
            port=self.port,
            name="ssh",
        )


class _Page:
    status_code = 200


def _run_doctor(doctor, monkeypatch, port, args=("doctor",), password="pw"):
    """`cpolar-connect doctor` from start to end, the tunnel leading to port.

    Args:
        args: The command line, for options (`-f json` goes before the
            command, `--no-ssh` after it)
        password: The cpolar password that is stored; None stores none
    """
    _Dashboard.port = port
    monkeypatch.setattr(doctor_module, "CpolarAuth", _Dashboard)
    monkeypatch.setattr(doctor_module, "TunnelManager", _Dashboard)
    monkeypatch.setattr(doctor_module.requests, "get", lambda *a, **k: _Page())
    monkeypatch.setenv("COLUMNS", "120")
    if password is not None:
        doctor.config_manager.set_password("user@example.com", password)
    return CliRunner().invoke(cli_module.cli, list(args))


def test_doctor_run_ends_with_the_ssh_test(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """The whole command: everything in order, the server included."""
    host_key = paramiko.RSAKey.generate(1024)
    _record_host_key(doctor_with_key, host_key)
    port, _server = ssh_server([host_key], authorized_keys=[_own_key(tmp_path)])

    result = _run_doctor(doctor_with_key, monkeypatch, port)

    assert result.exit_code == 0, result.output
    assert "Reached; its host key is the one on record" in result.output
    assert "The server accepts this machine's key" in result.output
    assert "Ready to connect" in result.output


@pytest.mark.posix_only
def test_doctor_run_does_not_try_a_key_that_is_reported_as_unusable(
    doctor_with_key, ssh_server, monkeypatch
):
    """The key the fixture leaves readable by others is an error already:
    the SSH test would only say the same again. Its row says that it was
    not made, and why."""
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)])

    result = _run_doctor(doctor_with_key, monkeypatch, port)

    assert result.exit_code == 1
    assert result.output.count("can be read by other users") == 1
    assert _rows(result.output)["SSH server"] == (
        "SKIP",
        "Not checked: needs a usable private key",
    )


def test_a_command_stays_on_one_line_however_long_it_is(
    doctor_with_key, monkeypatch, capsys
):
    """Wrapped by the terminal, it is still one line when selected and
    copied; broken up here, it would be pasted as two commands."""
    command = "chmod 600 /home/someone/" + "a_rather_long_directory/" * 5 + "id"
    doctor_with_key.add_check(
        "ssh_key", "error", "too open", advice=[("Close it", [command])]
    )
    monkeypatch.setenv("COLUMNS", "60")

    assert command in _shown(doctor_with_key, capsys)


def test_the_same_advice_is_given_once(doctor_with_key):
    """The dashboard that does not answer fails the network check and the
    login alike: two findings, and one thing to do about them."""
    advice = ("Check that the dashboard can be reached", ["curl -I https://x.test"])
    doctor_with_key.add_check("network", "error", "no answer", advice=[advice])
    doctor_with_key.add_check("cpolar_auth", "error", "no answer", advice=[advice])

    assert len(_failed(doctor_with_key)) == 2
    assert len(doctor_with_key._recommendations()) == 2  # one line each


def test_a_command_is_listed_once_though_two_findings_lead_to_it(doctor_with_key):
    """Seen on a real server: an account that shares its cpolar login and has
    no tunnel.name, and a host key that changed. Both are settled by naming
    the tunnel, each for a reason of its own. The reasons are both given; the
    command stands once, under the first."""
    command = "cpolar-connect -a default config set tunnel.name <tunnel name>"
    doctor_with_key.add_check(
        "tunnel_selection",
        "warning",
        "shares its login",
        advice=[("Pick this account's tunnel by its name", [command])],
    )
    doctor_with_key.add_check(
        "ssh_server",
        "error",
        "host key has changed",
        advice=[
            ("The tunnel may lead to another machine: pin the one you mean", [command]),
            (
                "Or clear the recorded key",
                ["cpolar-connect -a default config clear-hostkey"],
            ),
        ],
    )

    advice = "\n".join(doctor_with_key._recommendations())

    assert advice.count(command) == 1
    assert "Pick this account's tunnel by its name" in advice
    assert "The tunnel may lead to another machine" in advice
    assert "config clear-hostkey" in advice


@pytest.mark.parametrize(
    "reason",
    ["Session expired. Please re-authenticate.", "Invalid tunnel URL format: tcp://?"],
)
def test_dashboard_that_cannot_be_read_is_not_called_a_missing_tunnel(
    doctor_with_key, monkeypatch, reason
):
    """Only a tunnel that is not there is the server's doing. Whatever else
    goes wrong while reading the dashboard is reported as what it is, and
    without advice to restart cpolar on a server that may be running fine."""

    def unreadable():
        raise TunnelError(reason)

    failed = _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, unreadable)

    assert failed == [("Tunnel status", "error", reason)]
    assert "systemctl" not in "\n".join(doctor_with_key._recommendations())


def test_network_failure_while_reading_the_dashboard_is_about_the_tunnel(
    doctor_with_key, monkeypatch
):
    """The login had worked: it is not the authentication that failed."""

    def no_network():
        raise NetworkError("Network error: connection reset")

    failed = _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, no_network)

    assert failed == [("Tunnel status", "error", "Network error: connection reset")]
    advice = "\n".join(doctor_with_key._recommendations())
    assert "ping dashboard.cpolar.com" in advice
    assert "systemctl" not in advice


@pytest.mark.parametrize(
    "lookup_fails", [False, True], ids=["tunnel found", "lookup fails"]
)
def test_cpolar_session_of_a_diagnosis_is_closed_again(
    doctor_with_key, monkeypatch, lookup_fails
):
    """The connect flow and `status` log out when they are done; a diagnosis
    left its session open on cpolar's side every time it ran."""

    def lookup():
        if lookup_fails:
            raise TunnelError("Session expired. Please re-authenticate.")
        return _tunnel("ssh", [])

    monkeypatch.setattr(FakeAuth, "logouts", 0)

    _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, lookup)

    assert FakeAuth.logouts == 1


def test_tunnel_whose_name_does_not_resolve_here_is_found(doctor_with_key, monkeypatch):
    """Issue #3: login works and the tunnel is online, yet connecting fails,
    because this network's DNS will not resolve tunnel host names. A doctor
    that says "all good" there is no help."""
    failed = _doctor_with_tunnel_lookup(
        doctor_with_key,
        monkeypatch,
        lambda: _tunnel("ssh", []),
        dns_error=socket.gaierror(11001, "getaddrinfo failed"),
    )

    ((name, level, message),) = failed
    assert (name, level) == ("Tunnel DNS", "error")
    assert "1.tcp.cpolar.top does not resolve on this network" in message
    assert "getaddrinfo failed" in message  # the system's words, to search for
    advice = "\n".join(doctor_with_key._recommendations())
    assert "DNS" in advice and "hosts file" in advice
    # ...and not what to do about a tunnel that is down, which this is not
    assert "systemctl" not in advice


def test_tunnel_whose_name_resolves_is_said_to(doctor_with_key, monkeypatch):
    failed = _doctor_with_tunnel_lookup(
        doctor_with_key, monkeypatch, lambda: _tunnel("ssh", [])
    )

    assert failed == []
    found = {name: message for name, _status, message in _found(doctor_with_key)}
    assert found["Tunnel DNS"] == "1.tcp.cpolar.top resolves on this network"


def test_no_tunnel_means_no_name_to_resolve(doctor_with_key, monkeypatch):
    def not_found():
        raise TunnelNameNotFoundError("No online TCP tunnel named 'winpc'. Online: ssh")

    _doctor_with_tunnel_lookup(
        doctor_with_key,
        monkeypatch,
        not_found,
        dns_error=AssertionError("there is no name to ask the resolver about"),
    )

    assert "Tunnel DNS" not in [name for name, *_rest in _found(doctor_with_key)]


@pytest.mark.parametrize("name", ["ssh[home]", "lab[/]"])
def test_results_show_tunnel_names_literally(doctor_with_key, capsys, name):
    """Dashboard names are data, not Rich markup (which could even crash)."""
    doctor_with_key.add_check(
        "tunnel_selection", "warning", f"using the first one '{name}'"
    )

    doctor_with_key.display_results()

    assert name in capsys.readouterr().out.replace("\n", "")


@pytest.mark.parametrize(
    "finding",
    [
        # Chinese has no blanks to wrap at, and ends in a command to copy
        "该 cpolar 账号下有多条 SSH 隧道，已使用第一条 'default'（另有：ssh）。"
        "如需指定：cpolar-connect -a default config set tunnel.name <隧道名>",
        # A long path, twice, the second time in the command that puts it right
        "SSH private key /home/someone/.ssh/keys/id_ed25519_for_the_lab_server can"
        " be read by other users (mode 644), and ssh refuses to use such a key. Make"
        " it yours alone: chmod 600"
        " /home/someone/.ssh/keys/id_ed25519_for_the_lab_server",
        "找到活动隧道：tcp://12.tcp.vip.cpolar.cn:12345",
    ],
    ids=["chinese ending in a command", "path and command", "tunnel address"],
)
def test_results_show_a_finding_in_full_at_any_terminal_width(
    doctor_with_key, capsys, monkeypatch, last_column, finding
):
    """The details say what to do: a path, a tunnel address, a command. Where
    they do not fit on a line they go on to the next one. Cut short with "…",
    as they used to be, the tunnel address lost its end in an 80-column
    terminal, and the command its first word in one or its last in another."""
    doctor_with_key.add_check("ssh_key", "error", finding)

    for width in range(60, 141):
        monkeypatch.setenv("COLUMNS", str(width))
        doctor_with_key.display_results()

        shown = last_column(capsys.readouterr().out)
        assert "".join(finding.split()) in shown, f"at {width} columns"


def test_advice_for_another_account_names_that_account(monkeypatch, tmp_path):
    """`cpolar-connect -a work doctor`: the commands it recommends are typed
    in as they stand, and without `-a work` they set up the current account."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    manager = ConfigManager(account="work")

    without_config = doctor_module.Doctor(manager)
    assert without_config.check_config() is False

    manager.create_config({"username": "w@example.com", "server_user": "ubuntu"})
    without_password = doctor_module.Doctor(manager)
    assert without_password.check_password() is False

    for doctor, command in (
        (without_config, "cpolar-connect -a work init"),
        (without_password, "cpolar-connect -a work config set-password"),
    ):
        advice = "\n".join(doctor._recommendations())
        assert command in advice
        assert "cpolar-connect init" not in advice
        assert "cpolar-connect config" not in advice


# --- Accounts that cannot tell their machines apart --------------------------------


def _second_account(name="second", username="user@example.com", tunnel_name=None):
    ConfigManager(account=name).create_config(
        {
            "username": username,
            "server_user": "someone",
            "ssh_host_alias": f"cpolar-{name}",
            "tunnel_name": tunnel_name,
        }
    )


def test_accounts_on_one_login_without_tunnel_name_are_pointed_out(
    doctor_with_key, capsys
):
    """Machines on one cpolar login are told apart by tunnel.name alone. While
    only one of them is online nothing warns: the account then goes to that
    machine, whichever it is. Said without waiting for the day both are up."""
    _second_account()

    assert doctor_with_key.check_shared_login() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("Tunnel selection", "warning")
    assert "second" in message and "same cpolar login" in message
    assert "cpolar-connect" not in message
    shown = _shown(doctor_with_key, capsys)
    assert "cpolar-connect -a default config set tunnel.name <tunnel name>" in shown


@pytest.mark.parametrize(
    "others",
    [
        [],
        [{"username": "someone.else@example.com"}],
    ],
    ids=["no other account", "another cpolar login"],
)
def test_accounts_that_do_not_share_a_login_need_no_tunnel_name(
    doctor_with_key, others
):
    for number, settings in enumerate(others):
        _second_account(name=f"other{number}", **settings)

    assert doctor_with_key.check_shared_login() is True

    assert doctor_with_key.checks == []


def test_account_with_a_tunnel_name_is_told_apart_already(doctor_with_key):
    _second_account()
    doctor_with_key.config_manager.set("tunnel.name", "ssh")

    assert doctor_with_key.check_shared_login() is True

    assert doctor_with_key.checks == []


def test_login_is_compared_as_cpolar_compares_it(doctor_with_key):
    """An e-mail address: capitals and blanks around it make no other login."""
    _second_account(username=" User@Example.com ")

    assert doctor_with_key.check_shared_login() is False


def test_another_account_with_a_broken_config_does_not_stop_the_diagnosis(
    doctor_with_key, tmp_path
):
    _second_account()
    broken = tmp_path / ".cpolar_connect" / "accounts" / "second" / "config.json"
    broken.write_text("{ not json")

    assert doctor_with_key.check_shared_login() is True

    assert doctor_with_key.checks == []


def test_tunnel_name_is_not_advised_twice(doctor_with_key, monkeypatch):
    """Several tunnels are online and the warning about them has said it."""
    _second_account()
    _doctor_with_tunnel_lookup(
        doctor_with_key, monkeypatch, lambda: _tunnel("default", ["ssh"])
    )
    before = list(doctor_with_key.checks)

    assert doctor_with_key.check_shared_login() is True

    assert doctor_with_key.checks == before


# --- What the doctor is waiting for -------------------------------------------------


def test_doctor_says_what_it_is_waiting_for(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """The checks that wait for the network can take up to their time limits
    (the name lookup has none): a screen that stays as it is looks like a
    program that hangs. Each of them is announced as it begins."""
    host_key = paramiko.RSAKey.generate(1024)
    port, _server = ssh_server([host_key], authorized_keys=[_own_key(tmp_path)])
    announced = []
    monkeypatch.setattr(
        doctor_module.Doctor, "_progress", lambda self, text: announced.append(text)
    )

    result = _run_doctor(doctor_with_key, monkeypatch, port)

    assert result.exit_code == 0, result.output
    assert announced == [
        "Checking the network connection",
        "Logging in to cpolar",
        "Looking up the tunnel",
        "Resolving the tunnel's host name",
        "Trying the SSH connection",
    ]
    # ...and nothing of it is left in what a pipe or a log file receives
    for text in announced:
        assert text not in result.output


def test_doctor_says_when_it_goes_on_to_ask_about_a_first_connection(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """Two more connections, each of which can take its time."""
    _own_key(tmp_path)
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)])  # knows no key
    announced = []
    monkeypatch.setattr(
        doctor_module.Doctor, "_progress", lambda self, text: announced.append(text)
    )

    _run_doctor(doctor_with_key, monkeypatch, port)

    assert announced[-2:] == [
        "Trying the SSH connection",
        "Finding out how a first connection would install the key",
    ]


def test_config_that_cannot_be_read_is_a_finding_not_a_traceback(
    doctor_with_key, tmp_path
):
    """A damaged config file is what a diagnosis is for. Nothing else can be
    looked at without one, so the report ends there, with what to do."""
    config_file = tmp_path / ".cpolar_connect" / "accounts" / "default" / "config.json"
    config_file.write_text("{ not json")

    result = CliRunner().invoke(cli_module.cli, ["doctor"])

    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == 1
    assert "Invalid JSON in config file" in result.output
    lines = [line.strip() for line in result.output.splitlines()]
    assert "cpolar-connect -a default init" in lines
    assert "Password storage" not in result.output


# --- What is on record for the server, and the user's ssh config ---------------------


def test_host_key_check_reads_the_record_and_not_just_the_file(
    doctor_with_key, tmp_path
):
    """A host key file that is there says little: the record in it may be
    for another alias (the alias was changed since), which is the same to a
    connection as no record."""
    _record_host_key(doctor_with_key, paramiko.RSAKey.generate(1024))

    assert doctor_with_key.check_host_key() is True
    ((_name, _status, on_record),) = _found(doctor_with_key)
    assert on_record == "Host key recorded (verified on each connection)"

    doctor_with_key.config_manager.set("ssh.host_alias", "cpolar-renamed")
    renamed = doctor_module.Doctor()

    assert renamed.check_host_key() is True
    ((_name, _status, nothing_yet),) = _found(renamed)
    assert nothing_yet == "Will be recorded on first connection"


def test_damaged_host_key_record_is_an_error_said_once(
    doctor_with_key, tmp_path, ssh_server, monkeypatch, last_column
):
    """Connecting stops at a host key file it cannot read: an error, in the
    connect flow's words, which name the line. The SSH test would only run
    into the same file again."""
    _own_key(tmp_path)
    known_hosts = doctor_with_key.config_manager.known_hosts_file
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.write_text("cpolar-server ssh-ed25519 not-base64!!\n")
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)])

    result = _run_doctor(doctor_with_key, monkeypatch, port)

    assert result.exit_code == 1
    shown = last_column(result.output)  # the finding takes several lines
    assert shown.count("Cannotreadorupdatethehostkeyfile") == 1
    assert "line1isnotahostkeyrecord" in shown
    assert "Error(" not in shown  # no Python object printed as it stands
    assert "Notchecked:needsausablehostkeyfile" in shown  # the SSH test


def test_ssh_config_that_cannot_be_read_is_reported_in_the_connect_flows_words(
    doctor_with_key, tmp_path
):
    (tmp_path / ".ssh" / "config").mkdir(parents=True)  # a directory in its place

    assert doctor_with_key.check_ssh_config() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("SSH config", "error")
    assert message.startswith("Cannot read or update the SSH config file")
    assert "[Errno" not in message


# --- Faults of the program -----------------------------------------------------

INTERNAL_ERROR = "This check could not be completed (an internal error of the program)"


def test_fault_of_the_program_in_one_check_does_not_end_the_diagnosis(
    doctor_with_key, tmp_path, monkeypatch, caplog, last_column
):
    """What a check does not expect is a fault of this program, not a finding
    about the user's setup. It is reported as one, the traceback goes to the
    log, and the other checks are shown as usual."""

    def fault(self, *args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(doctor_module.SSHManager, "test_ssh_connection", fault)
    _own_key(tmp_path)  # a key the SSH test is run with

    result = _run_doctor(doctor_with_key, monkeypatch, port=22)

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    shown = last_column(result.output)
    assert "".join(INTERNAL_ERROR.split()) in shown
    assert "boom" not in result.output
    assert "Activetunnelfound:tcp://127.0.0.1:22" in shown
    logged = [record for record in caplog.records if record.exc_info]
    assert [str(record.exc_info[1]) for record in logged] == ["boom"]
    # ...and the user is told where that is
    assert f"the log file {cli_module._log_file()}" in result.output


def _fault(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    "check, takes_tunnel, name, faulty",
    [
        ("check_config", False, "Configuration file", "config"),
        ("check_password", False, "Password storage", "config"),
        ("check_network", False, "Network connectivity", "config"),
        ("check_cpolar_auth", False, "Cpolar authentication", "config"),
        ("check_shared_login", False, "Tunnel selection", "config"),
        ("check_ssh_key", False, "SSH private key", "config"),
        ("check_ssh_config", False, "SSH config", "config"),
        ("check_host_key", False, "Server host key", "config"),
        ("check_ssh_server", True, "SSH server", "config"),
        ("check_ssh_command", False, "SSH command", "which"),
        ("check_tunnel_dns", True, "Tunnel DNS", "resolver"),
    ],
)
def test_every_check_reports_a_fault_of_the_program_under_its_own_name(
    doctor_with_key, tmp_path, monkeypatch, caplog, check, takes_tunnel, name, faulty
):
    """Called on its own as well as in a run: no check passes the fault off
    as a finding about the user's setup, in the words of some exception."""
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text("Host cpolar-server\n")
    if faulty == "config":
        monkeypatch.setattr(ConfigManager, "get_config", _fault)
    elif faulty == "which":
        monkeypatch.setattr(doctor_module.shutil, "which", _fault)
    else:
        monkeypatch.setattr(doctor_module.socket, "getaddrinfo", _fault)
    args = [_tunnel("ssh", [])] if takes_tunnel else []

    assert getattr(doctor_with_key, check)(*args) is False

    assert _found(doctor_with_key) == [(name, "error", INTERNAL_ERROR)]
    logged = [record for record in caplog.records if record.exc_info]
    assert [str(record.exc_info[1]) for record in logged] == ["boom"]


def test_fault_of_the_program_while_looking_up_the_tunnel_is_not_about_the_login(
    doctor_with_key, monkeypatch
):
    """The login had worked and is reported as that."""
    failed = _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, _fault)

    assert failed == [("Tunnel status", "error", INTERNAL_ERROR)]
    assert ("Cpolar authentication", "ok") in [
        (name, status) for name, status, _message in _found(doctor_with_key)
    ]


def test_what_is_wrong_with_the_setup_is_still_a_finding_in_its_own_words(
    doctor_with_key,
):
    """A configuration that turns unreadable between two checks is the
    user's to put right, and is said as it is."""
    doctor_with_key.config_manager.config_file.write_text("{ not json")

    assert doctor_with_key.check_ssh_key() is False

    ((name, status, message),) = _found(doctor_with_key)
    assert (name, status) == ("SSH private key", "error")
    assert message.startswith("Invalid JSON in config file")


def test_internal_error_sends_the_user_to_the_log_file(doctor_with_key, monkeypatch):
    doctor_with_key.log_file = "/home/someone/.cpolar_connect/logs/cpolar.log"
    monkeypatch.setattr(doctor_module.shutil, "which", _fault)

    doctor_with_key.check_ssh_command()

    ((text, commands),) = doctor_with_key.advice
    assert text.endswith("the log file /home/someone/.cpolar_connect/logs/cpolar.log")
    assert commands == []


# --- What to do, as commands that can be run as they stand ----------------------


def _advised_commands(doctor):
    return [command for _text, commands in doctor.advice for command in commands]


def test_server_commands_carry_no_comment(doctor_with_key, monkeypatch):
    """They are copied to a prompt on the server. A `# ...` after a command
    is no comment at an interactive zsh prompt: its words are passed on to
    the command. What each is for is said in the lines of advice."""

    def offline():
        raise TunnelNotFoundError("No active tunnel found")

    _doctor_with_tunnel_lookup(doctor_with_key, monkeypatch, offline)

    assert _advised_commands(doctor_with_key) == [
        "sudo systemctl status cpolar",
        "sudo systemctl start cpolar",
        "cpolar tcp 22",
    ]
    assert len(doctor_with_key.advice) == 2  # the service, or a tunnel by hand


def _rejected_login(doctor, monkeypatch):
    from cpolar_connect.exceptions import AuthenticationError

    class Rejected(FakeAuth):
        def login(self, username=None, password=None):
            raise AuthenticationError("Login failed")

    monkeypatch.setattr(doctor_module, "CpolarAuth", Rejected)
    doctor.config_manager.set("cpolar.base_url", "https://dash.example.net")
    assert doctor.check_cpolar_auth() is False
    return [text for text, _commands in doctor.advice]


def test_rejected_login_is_to_be_tried_at_the_dashboard_the_account_uses(
    doctor_with_key, monkeypatch
):
    """Sentences are advice, not commands to copy; the address to try the
    login at is the account's own; and the one command is what stores the
    right credentials afterwards."""
    doctor_with_key.config_manager.set_password("user@example.com", "wrong")

    texts = _rejected_login(doctor_with_key, monkeypatch)

    assert "username and password" in texts[0]
    assert "https://dash.example.net" in texts[0]
    # Whichever of the two is wrong, the one thing to put right: the
    # username first, since the password is checked with it
    assert _advised_commands(doctor_with_key) == [
        "cpolar-connect -a default config set cpolar.username <e-mail>",
        "cpolar-connect -a default config set-password",
    ]


def test_rejected_login_with_the_password_of_the_environment_is_put_right_there(
    doctor_with_key, monkeypatch
):
    """Storing a password changes nothing while CPOLAR_PASSWORD is set: it
    is the one that is used. The username may still be what is wrong."""
    monkeypatch.setenv("CPOLAR_PASSWORD", "wrong")

    texts = _rejected_login(doctor_with_key, monkeypatch)

    assert "CPOLAR_PASSWORD" in texts[-1]
    assert _advised_commands(doctor_with_key) == [
        "cpolar-connect -a default config set cpolar.username <e-mail>"
    ]


# --- The rows of the results: the same ones on every run ------------------------

ROWS = [
    "Configuration file",
    "Password storage",
    "Network connectivity",
    "SSH private key",
    "SSH public key",
    "SSH config",
    "Server host key",
    "SSH command",
    "Cpolar authentication",
    "Tunnel status",
    "Tunnel DNS",
    "SSH server",
    "Key login",
]


def test_every_check_has_its_row_in_the_same_place_on_every_run(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """Whatever was found, and whatever could not be looked at: who knows the
    table finds each check where it always is. A check that is missing from
    it would leave them to guess whether it passed."""
    key = _own_key(tmp_path)
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)], authorized_keys=[key])

    without_password = _run_doctor(doctor_with_key, monkeypatch, port, password=None)
    in_order = _run_doctor(doctor_with_key, monkeypatch, port)

    assert in_order.exit_code == 0, in_order.output
    assert list(_rows(in_order.output)) == ROWS
    assert without_password.exit_code == 1
    assert list(_rows(without_password.output)) == ROWS


def test_check_that_was_not_made_says_what_it_lacked(
    doctor_with_key, tmp_path, monkeypatch
):
    """Without the cpolar password nothing can be asked of cpolar, and so
    on down the line: each row names the one thing it was waiting for."""
    _own_key(tmp_path)

    result = _run_doctor(doctor_with_key, monkeypatch, port=22, password=None)

    rows = _rows(result.output)
    assert rows["Password storage"][0] == "FAIL"
    assert rows["Cpolar authentication"] == (
        "SKIP",
        "Not checked: needs the cpolar password",
    )
    assert rows["Tunnel status"] == ("SKIP", "Not checked: needs a login to cpolar")
    assert rows["Tunnel DNS"] == ("SKIP", "Not checked: needs a tunnel")
    assert rows["SSH server"] == ("SKIP", "Not checked: needs a tunnel")
    assert rows["Key login"] == (
        "SKIP",
        "Not checked: needs a connection to the SSH server",
    )
    # What it lacked is one finding, with one thing to do about it
    assert result.output.count("cpolar-connect -a default config set-password") == 1


def test_tunnel_whose_name_does_not_resolve_is_not_tried(
    doctor_with_key, tmp_path, monkeypatch
):
    _own_key(tmp_path)

    def unresolved(host, *args, **kwargs):
        raise socket.gaierror(8, "nodename nor servname provided, or not known")

    monkeypatch.setattr(doctor_module.socket, "getaddrinfo", unresolved)

    result = _run_doctor(doctor_with_key, monkeypatch, port=22)

    assert result.exit_code == 1
    rows = _rows(result.output)
    assert rows["Tunnel status"][0] == "OK"
    assert rows["Tunnel DNS"][0] == "FAIL"
    assert rows["SSH server"] == (
        "SKIP",
        "Not checked: needs the tunnel's host name to resolve",
    )


def test_no_ssh_option_leaves_the_server_alone(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """`doctor --no-ssh`: for a script that runs often, or a server that
    counts login attempts. No connection is opened; the rows say that this
    was asked for, and the summary promises nothing about the server."""
    _own_key(tmp_path)
    port, server = ssh_server([paramiko.RSAKey.generate(1024)])  # takes no key

    result = _run_doctor(
        doctor_with_key, monkeypatch, port, args=("doctor", "--no-ssh")
    )

    assert server.connections == 0
    rows = _rows(result.output)
    assert rows["SSH server"] == ("SKIP", "Skipped (--no-ssh)")
    assert rows["Key login"] == ("SKIP", "Skipped (--no-ssh)")
    assert "SSH connection to the server itself was not tested" in result.output
    # A check that was not made is no finding: nothing to exit with
    assert result.exit_code == 0, result.output


def test_the_ssh_test_is_made_unless_it_is_switched_off(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """The counterpart: the same run without the option does go there."""
    _own_key(tmp_path)
    port, server = ssh_server([paramiko.RSAKey.generate(1024)])

    _run_doctor(doctor_with_key, monkeypatch, port)

    assert server.connections > 0


def test_a_check_has_one_row_and_the_rows_have_one_order(doctor_with_key):
    """Reporting again replaces what a check said before; only the findings
    about the choice of tunnel stand next to each other. The order is that
    of the table, not the one the checks were made in."""
    doctor_with_key.add_check("ssh_login", "ok", "accepted")
    doctor_with_key.add_check("tunnel_selection", "warning", "one")
    doctor_with_key.add_check("network", "ok", "fine")
    doctor_with_key.add_check("tunnel_selection", "warning", "another")
    doctor_with_key.add_check("network", "error", "no answer")

    assert _found(doctor_with_key) == [
        ("Network connectivity", "error", "no answer"),
        ("Tunnel selection", "warning", "one"),
        ("Tunnel selection", "warning", "another"),
        ("Key login", "ok", "accepted"),
    ]
    with pytest.raises(ValueError):
        doctor_with_key.add_check("no_such_check", "ok", "?")


def test_key_pair_that_does_not_exist_yet_is_nothing_to_find_fault_with(
    doctor_with_key, tmp_path
):
    """The first connection makes it. Both halves have their row."""
    (tmp_path / "id_rsa_cpolar").unlink()
    (tmp_path / "id_rsa_cpolar.pub").unlink()

    assert doctor_with_key.check_ssh_key() is True

    assert _found(doctor_with_key) == [
        ("SSH private key", "ok", "SSH key will be created on first connection"),
        ("SSH public key", "ok", "Will be created together with the private key"),
    ]


@pytest.mark.parametrize("messages", [Messages.EN, Messages.ZH], ids=["en", "zh"])
def test_every_check_has_a_name_and_every_name_a_check(messages):
    """The names are looked up by the check's id while the program runs,
    where the test of the keys that the source names does not see them."""
    named = {key for key in messages if key.startswith("doctor.check.")}
    assert named == {f"doctor.check.{check}" for check in doctor_module.CHECKS}


# --- For scripts: `doctor -f json` ------------------------------------------------


def test_json_output_is_the_diagnosis_and_nothing_else(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """Scripts go by `result`, and by the `id` and `status` of a check; the
    rest is for people. Nothing but the JSON document is on the output."""
    _own_key(tmp_path)
    host_key = paramiko.RSAKey.generate(1024)
    _record_host_key(doctor_with_key, host_key)
    port, _server = ssh_server([host_key])  # does not know the key yet

    result = _run_doctor(
        doctor_with_key, monkeypatch, port, args=("-f", "json", "doctor")
    )

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert list(report) == ["account", "result", "ssh_tested", "checks", "advice"]
    assert report["account"] == "default"
    assert report["result"] == "warnings"
    assert report["ssh_tested"] is True
    assert [(check["id"], check["status"]) for check in report["checks"]] == [
        ("config", "ok"),
        ("password", "ok"),
        ("network", "ok"),
        ("ssh_key", "ok"),
        ("ssh_public_key", "ok"),
        ("ssh_config", "ok"),
        ("host_key", "ok"),
        ("ssh_command", "ok"),
        ("cpolar_auth", "ok"),
        ("tunnel", "ok"),
        ("tunnel_dns", "ok"),
        ("ssh_server", "ok"),
        ("ssh_login", "warning"),
    ]
    assert report["checks"][0] == {
        "id": "config",
        "status": "ok",
        "name": "Configuration file",
        "message": "Configuration is valid",
    }
    (advice,) = report["advice"]
    assert sorted(advice) == ["commands", "text"]
    assert advice["commands"] == ["cpolar-connect -a default"]


def test_json_output_says_what_was_not_checked_and_exits_like_the_table(
    doctor_with_key, tmp_path, monkeypatch
):
    _own_key(tmp_path)

    result = _run_doctor(
        doctor_with_key,
        monkeypatch,
        port=22,
        args=("-f", "json", "doctor"),
        password=None,
    )

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert (report["result"], report["ssh_tested"]) == ("errors", False)
    status = {check["id"]: check["status"] for check in report["checks"]}
    assert status["password"] == "error"
    assert [check for check, ended in status.items() if ended == "skipped"] == [
        "cpolar_auth",
        "tunnel",
        "tunnel_dns",
        "ssh_server",
        "ssh_login",
    ]


def test_json_output_keeps_its_ids_in_any_language(
    doctor_with_key, tmp_path, monkeypatch
):
    """`id` and `status` are the same whatever the language of the
    interface; and the document is plain ASCII, which every terminal and
    pipe can carry, whatever their encoding."""
    _own_key(tmp_path)
    monkeypatch.setenv("CPOLAR_LANG", "zh")

    result = _run_doctor(
        doctor_with_key,
        monkeypatch,
        port=22,
        args=("-f", "json", "doctor", "--no-ssh"),
    )

    assert result.exit_code == 0, result.output
    assert result.output.isascii()
    report = json.loads(result.output)
    first, last = report["checks"][0], report["checks"][-1]
    assert (first["id"], first["status"], first["name"]) == ("config", "ok", "配置文件")
    assert (last["id"], last["status"]) == ("ssh_login", "skipped")
    assert last["message"] == "已跳过（--no-ssh）"


def test_json_output_for_a_config_that_cannot_be_read_is_that_one_finding(
    doctor_with_key, tmp_path
):
    config_file = tmp_path / ".cpolar_connect" / "accounts" / "default" / "config.json"
    config_file.write_text("{ not json")

    result = CliRunner().invoke(cli_module.cli, ["-f", "json", "doctor"])

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["result"] == "errors"
    assert [(check["id"], check["status"]) for check in report["checks"]] == [
        ("config", "error")
    ]
    assert report["advice"][0]["commands"] == ["cpolar-connect -a default init"]


def test_json_output_reports_a_key_that_cannot_be_installed_as_an_error(
    doctor_with_key, tmp_path, ssh_server, monkeypatch
):
    """The server is there (ok), the login cannot come about (error), and the
    run exits with 1: what a script needs to tell "connect once" from "this
    will not work"."""
    _own_key(tmp_path)
    port, _server = ssh_server([paramiko.RSAKey.generate(1024)], offers="publickey")

    result = _run_doctor(
        doctor_with_key, monkeypatch, port, args=("-f", "json", "doctor")
    )

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert (report["result"], report["ssh_tested"]) == ("errors", True)
    status = {check["id"]: check["status"] for check in report["checks"]}
    assert (status["ssh_server"], status["ssh_login"]) == ("ok", "error")
    commands = [
        command for advice in report["advice"] for command in advice["commands"]
    ]
    assert commands == [
        "cpolar-connect -a default config set ssh.key_path <private key>"
    ]


@pytest.mark.parametrize("readme", ["README.md", "README_en.md"])
def test_readme_lists_every_check_by_the_id_scripts_go_by(readme):
    """The ids are what scripts are told to go by: a check that is added
    gets its line in the table of both READMEs."""
    text = (Path(__file__).parent.parent / readme).read_text(encoding="utf-8")

    assert [check for check in doctor_module.CHECKS if f"`{check}`" not in text] == []
