import os
from pathlib import Path

from click.testing import CliRunner

from cpolar_connect.cli import cli
from cpolar_connect.config import ConfigManager


def test_status_local_only_without_password(monkeypatch, tmp_path: Path):
    # Do not enforce language; accept zh/en output
    monkeypatch.delenv("CPOLAR_PASSWORD", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    cm = ConfigManager()
    cm.create_config(
        {
            "username": "user@example.com",
            "server_user": "ubuntu",
            "ports": [8888],
            "auto_connect": True,
        }
    )

    runner = CliRunner()
    result = runner.invoke(cli, ["status"])  # should degrade to local-only, not error

    assert result.exit_code == 0
    out = result.output
    assert (
        "Offline (local-only)" in out
        or "Password not available" in out
        or "离线（仅本地）" in out
        or "缺少密码" in out
    )
    # Field labels may be English regardless; table content should include these keywords
    assert "SSH Alias" in out or "SSH 别名" in out
    assert "Forward Ports" in out or "端口" in out


def test_status_shows_a_long_key_path_in_full(last_column):
    """A path that does not fit on its line in an 80-column terminal goes on
    to the next one; cut short with "…" it can be neither read nor copied."""
    key_path = "~/.ssh/keys/id_ed25519_for_the_lab_server_in_building_three"
    ConfigManager().create_config(
        {
            "username": "user@example.com",
            "server_user": "ubuntu",
            "ssh_key_path": key_path,
        }
    )

    result = CliRunner().invoke(cli, ["status"])

    assert result.exit_code == 0, result.output
    # last_column drops all whitespace, and a home directory may hold some
    expanded = "".join(os.path.expanduser(key_path).split())
    assert expanded in last_column(result.output)
