"""
Tests for cli._verify_cpolar_credentials - credential verification at `init`
and by `config set-password`.

The helper must delegate to CpolarAuth (single login implementation) and
support a custom base_url instead of hardcoding the official dashboard.
"""

import pytest
from click.testing import CliRunner

from cpolar_connect import cli as cli_module
from cpolar_connect.config import ConfigManager
from cpolar_connect.exceptions import AuthenticationError, NetworkError


class FakeAuth:
    """Stands in for CpolarAuth; records constructor args."""

    captured = {}

    def __init__(self, config_manager=None, base_url=None):
        FakeAuth.captured["base_url"] = base_url
        self.login_error = None

    def login(self, username=None, password=None):
        FakeAuth.captured["username"] = username
        if FakeAuth.captured.get("fail"):
            raise AuthenticationError("bad credentials")
        return object()

    def logout(self):
        pass


def test_passes_base_url_through(monkeypatch):
    FakeAuth.captured = {}
    monkeypatch.setattr(cli_module, "CpolarAuth", FakeAuth)
    cli_module._verify_cpolar_credentials("u", "p", base_url="https://example.com")
    assert FakeAuth.captured["base_url"] == "https://example.com"


def test_returns_true_on_successful_login(monkeypatch):
    FakeAuth.captured = {}
    monkeypatch.setattr(cli_module, "CpolarAuth", FakeAuth)
    assert cli_module._verify_cpolar_credentials("u", "p") is True
    assert FakeAuth.captured["username"] == "u"


def test_returns_false_on_authentication_error(monkeypatch):
    FakeAuth.captured = {"fail": True}
    monkeypatch.setattr(cli_module, "CpolarAuth", FakeAuth)
    assert cli_module._verify_cpolar_credentials("u", "p") is False


# --- `config set-password`: the password alone, checked before it is stored ------
# The cpolar password changes on cpolar's side (or was never stored): the fix
# is this one question, not the whole of `init` again.


class Cpolar:
    """cpolar's login as these tests script it: the password it accepts, or
    that it cannot be reached. Remembers what it was asked."""

    accepts = "right"
    reachable = True
    logins = []
    logouts = 0

    def __init__(self, config_manager=None, base_url=None):
        self.base_url = base_url

    def login(self, username=None, password=None):
        if not Cpolar.reachable:
            raise NetworkError("Network error: timed out")
        Cpolar.logins.append((self.base_url, username, password))
        if password != Cpolar.accepts:
            raise AuthenticationError("Login failed")
        return object()

    def logout(self):
        Cpolar.logouts += 1


def _fail_if_asked(*args, **kwargs):
    raise AssertionError("only the password is asked for")


@pytest.fixture
def account(monkeypatch):
    """An account with a configuration, and cpolar scripted."""
    manager = ConfigManager()
    manager.create_config(
        {
            "username": "user@example.com",
            "server_user": "ubuntu",
            "base_url": "https://dash.example.net",
        }
    )
    monkeypatch.setattr(cli_module, "CpolarAuth", Cpolar)
    monkeypatch.setattr(Cpolar, "reachable", True)
    monkeypatch.setattr(Cpolar, "logins", [])
    monkeypatch.setattr(Cpolar, "logouts", 0)
    for prompt in ("text", "confirm", "select"):
        monkeypatch.setattr(cli_module.Prompts, prompt, _fail_if_asked)
    return manager


def _set_password(monkeypatch, typed, *args):
    """Run `config set-password` with this typed at its prompt (None: the
    prompt is left with Ctrl-C)."""
    asked = []

    def prompt(self, message):
        asked.append(message)
        return typed

    monkeypatch.setattr(cli_module.Prompts, "password", prompt)
    result = CliRunner().invoke(cli_module.cli, [*args, "config", "set-password"])
    assert len(asked) <= 1  # asked once, never again
    return result


def test_set_password_stores_what_cpolar_accepts(account, monkeypatch):
    """Checked with the login the account uses: its username, at its
    dashboard. The session of the check is closed again."""
    result = _set_password(monkeypatch, "right")

    assert result.exit_code == 0, result.output
    assert account.get_password("user@example.com") == "right"
    assert Cpolar.logins == [("https://dash.example.net", "user@example.com", "right")]
    assert Cpolar.logouts == 1
    assert "Password stored for account 'default'" in result.output


def test_set_password_keeps_what_was_stored_when_cpolar_rejects_the_new_one(
    account, monkeypatch
):
    """A typing error must not replace a password that works (or leave a
    wrong one for every later connection to fail on)."""
    account.set_password("user@example.com", "old")

    result = _set_password(monkeypatch, "wrong")

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert account.get_password("user@example.com") == "old"
    assert "user@example.com" in result.output
    assert "nothing was stored" in result.output


def test_set_password_stores_unchecked_when_cpolar_cannot_be_reached(
    account, monkeypatch
):
    """As `init` does: being offline is no reason to refuse, but the user is
    told that nobody checked."""
    monkeypatch.setattr(Cpolar, "reachable", False)

    result = _set_password(monkeypatch, "typed-offline")

    assert result.exit_code == 0, result.output
    assert account.get_password("user@example.com") == "typed-offline"
    assert "stored without being checked" in result.output
    assert "Network error: timed out" in result.output


@pytest.mark.parametrize(
    "typed, exit_code, said",
    [(None, 0, "cancelled"), ("", 1, "No password entered")],
    ids=["ctrl-c", "just enter"],
)
def test_set_password_without_a_password_stores_nothing(
    account, monkeypatch, typed, exit_code, said
):
    account.set_password("user@example.com", "old")

    result = _set_password(monkeypatch, typed)

    assert result.exit_code == exit_code, result.output
    assert said in result.output
    assert account.get_password("user@example.com") == "old"
    assert Cpolar.logins == []


def test_set_password_is_for_the_account_that_is_named(account, monkeypatch):
    work = ConfigManager(account="work")
    work.create_config(
        {
            "username": "work@example.com",
            "server_user": "ubuntu",
            "ssh_host_alias": "cpolar-work",
        }
    )

    result = _set_password(monkeypatch, "right", "-a", "work")

    assert result.exit_code == 0, result.output
    assert work.get_password("work@example.com") == "right"
    assert account.get_password("user@example.com") is None
    assert Cpolar.logins[0][1] == "work@example.com"
    assert "Password stored for account 'work'" in result.output


def test_set_password_replaces_a_password_file_that_cannot_be_read(
    account, monkeypatch
):
    """The very case in which the tool tells the user to run this."""
    account.set_password("user@example.com", "old")
    account.password_file.write_bytes(b"\xff\xfe\xfa")  # no text

    result = _set_password(monkeypatch, "right")

    assert result.exit_code == 0, result.output
    assert account.get_password("user@example.com") == "right"


def test_set_password_says_when_the_environment_has_the_last_word(account, monkeypatch):
    """CPOLAR_PASSWORD is what gets used while it is set: storing another
    password changes nothing until it is gone."""
    monkeypatch.setenv("CPOLAR_PASSWORD", "from-the-environment")

    result = _set_password(monkeypatch, "right")

    assert result.exit_code == 0, result.output
    assert account.password_file.read_text(encoding="utf-8") == "right"
    assert "CPOLAR_PASSWORD is set" in result.output


def test_set_password_without_a_configuration_says_how_to_make_one(monkeypatch):
    monkeypatch.setattr(cli_module, "CpolarAuth", Cpolar)

    result = _set_password(monkeypatch, "right", "-a", "work")

    assert result.exit_code == 1
    assert "cpolar-connect -a work init\n" in result.output


def test_checking_credentials_closes_its_session_again(monkeypatch):
    """`init` checks them too. The login of a check is not one to leave
    open on cpolar's side."""
    monkeypatch.setattr(cli_module, "CpolarAuth", Cpolar)
    monkeypatch.setattr(Cpolar, "logouts", 0)

    assert cli_module._verify_cpolar_credentials("u", "right") is True
    assert cli_module._verify_cpolar_credentials("u", "wrong") is False

    assert Cpolar.logouts == 2
