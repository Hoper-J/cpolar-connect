#!/usr/bin/env python3
"""
Cpolar Connect - CLI Entry Point
"""

import json
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional

import click
from rich.console import Console
from rich.markup import escape

from . import __version__
from .auth import CpolarAuth
from .config import (
    DEFAULT_ACCOUNT,
    ConfigError,
    ConfigManager,
    read_current_account,
    resolve_account,
    validate_account_name,
    write_current_account,
)
from .exceptions import (
    AuthenticationError,
    HostKeyChangedError,
    KeyFileTooOpenError,
    NetworkError,
    PasswordFileError,
    PasswordLoginUnavailableError,
    ServerUnreachableError,
    SSHError,
    TunnelError,
    TunnelNameNotFoundError,
    TunnelNotFoundError,
    WindowsServerKeyError,
)
from .i18n import _
from .prompts import Prompts
from .ssh import SSHManager, load_private_key
from .tunnel import TunnelInfo, TunnelManager, selection_warnings

console = Console()
logger = logging.getLogger(__name__)

# What the run in progress was asked for (the group's ctx.obj: its prompts,
# its output format). Kept for main(), which reports an error that nothing
# expected after click's context is gone
_run: dict = {}


def _display_width(text: str) -> int:
    """Calculate display width considering CJK characters"""
    width = 0
    for char in text:
        # CJK Unified Ideographs range
        if "\u4e00" <= char <= "\u9fff":
            width += 2
        # CJK Extension A
        elif "\u3400" <= char <= "\u4dbf":
            width += 2
        # Fullwidth ASCII variants
        elif "\uff00" <= char <= "\uffef":
            width += 2
        else:
            width += 1
    return width


def _pad_label(label: str, target_width: int) -> str:
    """Pad label to target display width"""
    current_width = _display_width(label)
    padding = target_width - current_width
    return label + " " * max(0, padding)


def _setup_logging(config_manager: Optional[ConfigManager] = None):
    """Configure rotating file logging under ~/.cpolar_connect/logs.

    Priority for level: env CPOLAR_LOG_LEVEL > config.log_level > INFO.
    Runs before account resolution, so config_manager is usually None;
    _get_config_manager raises the level from config afterwards.
    """
    # Avoid duplicate handlers if CLI is re-entered
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return

    level_name = os.environ.get("CPOLAR_LOG_LEVEL")
    level = logging.INFO
    if level_name:
        level = getattr(logging, level_name.upper(), logging.INFO)
    elif config_manager is not None:
        try:
            cfg = config_manager.get_config()
            level = getattr(logging, cfg.log_level.upper(), logging.INFO)
        except Exception:
            level = logging.INFO

    logs_dir = Path.home() / ".cpolar_connect" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "cpolar.log"
    handler = RotatingFileHandler(
        str(log_path), maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    fmt = logging.Formatter(
        fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(fmt)
    root.setLevel(level)
    root.addHandler(handler)


def _log_file() -> Optional[str]:
    """The file this run's log goes to, if logging to a file was set up."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, RotatingFileHandler):
            return handler.baseFilename
    return None


def _report_internal_error(error: Exception) -> None:
    """Report an error that no command expected: a fault of this program.

    The user gets one line: the kind of error, its message, and where the
    details are. The traceback is for whoever looks into it, and goes to
    the log.
    """
    kind = type(error).__name__
    log_file = _log_file()
    if log_file is not None:
        # CRITICAL: written whatever log level the account has set, since
        # the user is told to look for it there
        logger.critical("Unexpected error", exc_info=error)

    if _run.get("output_format") == "json":
        data = {"error": f"internal_error: {kind}: {error}"}
        if log_file is not None:
            data["log_file"] = log_file
        print(json.dumps(data))
        return

    if log_file is not None:
        message = _("error.internal_logged", kind=kind, error=error, log=log_file)
    else:
        message = _("error.internal", kind=kind, error=error)
    # The run's own prompts know of a spinner line that was left open
    prompts = _run.get("prompts") or Prompts()
    prompts.log_error(message)


def _account_callback(ctx, param, value):
    if value is not None:
        # ctx.meta is shared across the context tree, so both spellings
        # (`cpc -a x cmd` and `cpc cmd -a x`) land in the same place
        ctx.meta["account"] = value
    return value


def account_option(f):
    """Register -a/--account on a command; the value lands in ctx.meta.

    click group options must precede the subcommand; registering the same
    option on every command makes both spellings work.
    """
    return click.option(
        "-a",
        "--account",
        expose_value=False,
        callback=_account_callback,
        metavar="NAME",
        help="Use account for this invocation / 本次调用使用指定账户",
    )(f)


def _get_config_manager(ctx) -> ConfigManager:
    """Lazily build the ConfigManager once -a/env/current are resolvable."""
    root = ctx.find_root()
    if root.obj.get("config_manager") is None:
        p: Prompts = root.obj["prompts"]
        try:
            name = resolve_account(ctx.meta.get("account"))
            config_manager = ConfigManager(account=name)
            config_manager.ensure_migrated()
        except ConfigError as e:
            p.log_error(_("error.config", error=e))
            sys.exit(1)
        # Honor the account's configured log level (env var still wins)
        if not os.environ.get("CPOLAR_LOG_LEVEL"):
            try:
                cfg = config_manager.get_config()
                level = getattr(logging, cfg.log_level.upper(), None)
                if level is not None:
                    logging.getLogger().setLevel(level)
            except ConfigError:
                pass
        root.obj["config_manager"] = config_manager
    return root.obj["config_manager"]


def _verify_cpolar_credentials(
    username: str, password: str, base_url: Optional[str] = None
) -> bool:
    """
    Verify cpolar credentials without requiring a saved config.

    Args:
        username: Cpolar username/email
        password: Cpolar password
        base_url: Dashboard base URL (defaults to the official dashboard)

    Returns:
        True if credentials are valid, False otherwise

    Raises:
        NetworkError: If network connection fails
    """
    auth = CpolarAuth(base_url=base_url)
    try:
        auth.login(username=username, password=password)
        return True
    except AuthenticationError:
        return False
    finally:
        # The login of a check: not one to leave open on cpolar's side
        # (logout does nothing after a login that failed)
        auth.logout()


def _print_server_hint(p: Prompts, intro_key: str = "tunnel.server_hint") -> None:
    """Tell the user which commands to run on the server to bring up cpolar.

    Each on a line of its own with nothing after it, to be copied to a
    prompt as it stands. What it is for is said by the line above.
    """
    p.log_hint(_(intro_key))
    for key in ("doctor.cmd.server.status", "doctor.cmd.server.start"):
        p.log_hint(f"  {_(key)}")
    p.log_hint(_("hint.manual_tunnel"))
    p.log_hint(f"  {_('doctor.cmd.server.tunnel')}")


def _print_tunnel_name_hint(p: Prompts, account: str) -> None:
    """The configured tunnel is not online: a wrong name, or its machine is down."""
    p.log_hint(
        _(
            "hint.tunnel_name_wrong",
            command=_("hint.set_tunnel_name_command", account=account),
        )
    )
    _print_server_hint(p, intro_key="hint.tunnel_machine_down")


def _print_remedy(
    p: Prompts,
    error: Exception,
    account: str,
    auto_picked: Optional[TunnelInfo] = None,
    recorded_alias: Optional[str] = None,
) -> None:
    """Say what to do about a failed connection, where that is known.

    The one place that decides which hint follows which error, for every
    command. A subclass is asked about before its base class.

    Args:
        auto_picked: The tunnel in use, if the account has no tunnel.name
            and it was therefore picked automatically
        recorded_alias: The SSH alias whose Host block was given the
            tunnel's address although the server could not be reached
    """
    if isinstance(error, TunnelNameNotFoundError):
        _print_tunnel_name_hint(p, account)
    elif isinstance(error, TunnelNotFoundError):
        _print_server_hint(p)
    elif isinstance(error, HostKeyChangedError):
        # The error is never downgraded; the hints only name benign causes
        if auto_picked is not None:
            # The machine is chosen anew on every run: with several machines
            # on one cpolar login this may be just another machine, and
            # clearing the recorded key would then re-point the account at it
            p.log_hint(
                _(
                    "hint.host_key_changed_auto_tunnel",
                    tunnel=auto_picked.name,
                    command=_("hint.set_tunnel_name_command", account=account),
                )
            )
        p.log_hint(_("hint.host_key_changed", account=account))
    elif isinstance(error, KeyFileTooOpenError):
        p.log_hint(_("hint.ssh_key_too_open", command=error.command))
    elif isinstance(error, PasswordFileError):
        p.log_hint(_("hint.password_unreadable", account=account))
    elif isinstance(error, PasswordLoginUnavailableError):
        p.log_hint(
            _(
                "hint.password_login_unavailable",
                public_key=error.public_key_path,
                account=account,
            )
        )
    elif isinstance(error, WindowsServerKeyError):
        p.log_hint(
            _(
                "hint.windows_server_key",
                public_key=error.public_key_path,
                account=account,
            )
        )
    elif isinstance(error, ServerUnreachableError):
        if recorded_alias is not None:
            # Whoever resolves or reaches the address by other means (a
            # script, another network) finds it in the Host block
            p.log_hint(_("hint.address_recorded", alias=recorded_alias))


def _record_unreached_address(
    p: Prompts,
    ssh_manager: SSHManager,
    tunnel_info: TunnelInfo,
    ports: List[int],
) -> Optional[str]:
    """Write the tunnel's address to the Host block of a server that could
    not be reached; returns the SSH alias if that was done.

    Where the tunnel is comes from the dashboard, and stays right when this
    machine cannot get there (a network whose DNS will not resolve the
    tunnel's name, a blocked port). ssh, editors and the user's own scripts
    look the address up in the Host block, so it is brought up to date
    before the run gives up.
    """
    if tunnel_info.other_candidates:
        # One of several tunnels that qualified equally, possibly another
        # machine's: the address in the block may be the right one still
        return None
    try:
        ssh_manager.update_ssh_config(tunnel_info, ports)
    except SSHError as e:
        # Worth saying, but not what ends this run
        p.log_warn(str(e))
        return None
    return ssh_manager.host_alias


def _connect_command(account: str) -> str:
    """The command that connects this account, as short as it can be.

    Plain `cpolar-connect` where that means this account anyway, which is
    the everyday case; otherwise the account is named, so that the command
    works as printed.
    """
    try:
        plain_means = resolve_account(None)
    except ConfigError:
        plain_means = None
    if plain_means == account:
        return "cpolar-connect"
    return f"cpolar-connect -a {account}"


def _warn_ambiguous_tunnel(p: Prompts, tunnel_info, account: str) -> None:
    """Several machines share this cpolar account: say which tunnel was used,
    and on a line of its own what to do about it."""
    for warning in selection_warnings(tunnel_info, account):
        p.log_warn(warning.text)
        p.log_hint(warning.hint)


def _display_value(value) -> str:
    """Render a config value; an unset optional setting is not shown as None."""
    return _("config.value_unset") if value is None else str(value)


def _note_config_side_effects(
    p: Prompts, config_manager: ConfigManager, key: str, old_value, new_value
) -> None:
    """Point out what a changed setting means for the next connection."""
    # `config get/set` take "tunnel.name" and "tunnel_name" alike
    setting = key.replace(".", "_")
    if setting == "tunnel_name":
        # Host keys are recorded per account, not per tunnel
        if new_value != old_value and config_manager.known_hosts_file.exists():
            p.log_warn(
                _("warning.tunnel_changed_hostkey", account=config_manager.account)
            )
    elif setting == "ssh_key_path":
        key_path = Path(os.path.expanduser(str(new_value)))
        try:
            load_private_key(key_path)
        except FileNotFoundError:
            p.log_warn(_("warning.ssh_key_missing", path=key_path))
        except SSHError as e:
            p.log_warn(str(e))


def _run_connect(ctx):
    """Run the connection flow with step-style output."""
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    skip_confirm = ctx.obj["skip_confirm"]
    output_format = ctx.obj["output_format"]

    if not config_manager.config_exists():
        p.log_error(_("cli.no_config", account=config_manager.account))
        sys.exit(1)

    try:
        config = config_manager.get_config()
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)

    # Check password availability
    try:
        password = config_manager.get_password(config.username)
    except PasswordFileError as e:
        # Not "no password": said as it is, with what puts it right
        p.log_error(str(e))
        _print_remedy(p, e, config_manager.account)
        sys.exit(1)
    if not password:
        p.log_error(_("auth.password_required", account=config_manager.account))
        sys.exit(1)

    p.intro(_("cli.connecting_server"))

    auth = None
    tunnel_info = None
    recorded_alias = None
    try:
        # Step 1: Authenticate
        p.step(_("prompts.step_auth"))
        p.spinner_message(_("auth.csrf_token"))
        auth = CpolarAuth(config_manager)
        session = auth.login()
        p.spinner_done(_("auth.login_success"))

        # Step 2: Get tunnel info
        p.step(_("prompts.step_tunnel"))
        p.spinner_message(_("tunnel.fetching"))
        tunnel_manager = TunnelManager(session, config.base_url)
        tunnel_info = tunnel_manager.get_tunnel_info(config.tunnel_name)
        p.spinner_done(_("prompts.tunnel_found", url=tunnel_info.url))
        _warn_ambiguous_tunnel(p, tunnel_info, config_manager.account)

        # Show connection summary
        ports_str = ", ".join(str(port) for port in config.ports)

        # Calculate max label width for alignment (including colon)
        labels = [
            _("label.host") + ":",
            _("label.user") + ":",
            _("label.alias") + ":",
            _("label.ports") + ":",
        ]
        max_width = max(_display_width(label) for label in labels)

        summary = f"""\
{_pad_label(_('label.host') + ':', max_width)} {tunnel_info.hostname}:{tunnel_info.port}
{_pad_label(_('label.user') + ':', max_width)} {config.server_user}
{_pad_label(_('label.alias') + ':', max_width)} {config.ssh_host_alias}
{_pad_label(_('label.ports') + ':', max_width)} {ports_str}"""
        p.note(summary, _("prompts.summary_connection"))

        # Confirm connection (unless -y or auto_connect is enabled)
        if not skip_confirm and not config.auto_connect:
            if not p.confirm(_("prompts.confirm_connect"), default=True):
                p.outro_cancel(_("prompts.cancelled"))
                return

        # Step 3: Test SSH connection
        p.step(_("prompts.step_ssh"))
        ssh_manager = SSHManager(
            config, known_hosts_path=config_manager.known_hosts_file
        )
        p.spinner_message(_("ssh.testing_connection"))
        try:
            can_connect = ssh_manager.test_ssh_connection(
                tunnel_info.hostname, tunnel_info.port
            )
        except ServerUnreachableError:
            # Only here: a server that was reached and then refused (its
            # host key, most of all) must never become what the alias
            # points at
            recorded_alias = _record_unreached_address(
                p, ssh_manager, tunnel_info, config.ports
            )
            raise

        # Bootstrap key access if needed (first connection)
        server_password = None
        if not can_connect:
            p.spinner_done(_("prompts.first_connection"), success=False)
            p.log_warn(_("warning.first_connection"))

            # Our key pair must exist before any upload attempt
            if ssh_manager.generate_ssh_key():
                p.log_success(_("ssh.key_generated", path=ssh_manager.private_key_path))

            # Try existing keys (agent/default) before asking for a password
            p.spinner_message(_("ssh.trying_existing_keys"))
            existing_result = ssh_manager.upload_public_key_with_existing_keys(
                tunnel_info.hostname, tunnel_info.port
            )
            if existing_result is not None:
                p.spinner_done(_("ssh.key_uploaded_via_existing"))
            else:
                # The server password is the other way to get the key
                # installed, where the server takes one. It is asked first:
                # a password typed for a server that takes none comes to
                # nothing, and the user is told what does work instead
                try:
                    ssh_manager.require_password_login(
                        tunnel_info.hostname, tunnel_info.port
                    )
                except PasswordLoginUnavailableError:
                    p.spinner_done(_("ssh.existing_keys_not_accepted"), success=False)
                    raise
                p.spinner_done(_("ssh.existing_keys_failed"), success=False)
                server_password = p.password(
                    _("prompts.enter_server_password", user=config.server_user)
                )
                if server_password is None:
                    p.outro_cancel(_("prompts.cancelled"))
                    return
        else:
            p.spinner_done(_("ssh.connection_ok"))

        # Step 4: Setup and Connect
        p.step(_("prompts.step_connect"))

        # A key the server accepts is left alone: nothing is generated, and
        # no .pub is written next to a key the user brought along
        if can_connect:
            p.log_info(_("ssh.key_exists", path=ssh_manager.private_key_path))

        # Upload public key with password (existing keys didn't work).
        # An empty password is still tried: servers with PermitEmptyPasswords
        # accept it, all others reject it with a clear auth error.
        if server_password is not None:
            p.spinner_message(_("ssh.uploading_key"))
            key_uploaded = ssh_manager.upload_public_key(
                tunnel_info.hostname, tunnel_info.port, server_password
            )
            if key_uploaded:
                p.spinner_done(_("ssh.key_uploaded"))
            else:
                p.spinner_done(_("warning.ssh_key_exists"))

        # Verify connection after any upload
        if not can_connect:
            if not ssh_manager.test_ssh_connection(
                tunnel_info.hostname, tunnel_info.port
            ):
                raise SSHError(_("error.ssh_auth_failed"))

        # Update SSH config
        ssh_manager.update_ssh_config(tunnel_info, config.ports)
        p.log_success(_("ssh.config_updated"))

        # Connect if auto_connect is enabled
        if config.auto_connect:
            p.outro(_("prompts.connected"))
            ssh_manager.connect(tunnel_info, config.ports)
        else:
            p.log_info(f"ssh {ssh_manager.host_alias}")
            command = _connect_command(config_manager.account)
            p.outro(_("prompts.setup_complete", command=command))

    except (AuthenticationError, TunnelError, SSHError, NetworkError) as e:
        p.log_error(_("error.connection_failed", error=e))
        auto_picked = tunnel_info if config.tunnel_name is None else None
        _print_remedy(p, e, config_manager.account, auto_picked, recorded_alias)
        sys.exit(1)
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)
    finally:
        if auth:
            try:
                auth.logout()
            except Exception:
                pass


@click.group(invoke_without_command=True)
@click.version_option(version=__version__, help="Show version / 显示版本")
@click.option(
    "-y", "--yes", is_flag=True, help="Skip confirmation prompts / 跳过确认提示"
)
@click.option(
    "-f",
    "--format",
    "output_format",
    type=click.Choice(["text", "json"]),
    default="text",
    help="Output format / 输出格式",
)
@click.option("-q", "--quiet", is_flag=True, help="Quiet mode / 静默模式")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def cli(ctx, yes, output_format, quiet):
    """Manage cpolar tunnels and SSH / 管理 cpolar 隧道与 SSH"""
    ctx.ensure_object(dict)
    # Built lazily by _get_config_manager: the subcommand's own -a option
    # is not parsed yet when this callback runs
    ctx.obj["config_manager"] = None
    ctx.obj["skip_confirm"] = yes
    ctx.obj["output_format"] = output_format
    ctx.obj["quiet"] = quiet
    ctx.obj["prompts"] = Prompts(skip_confirm=yes, quiet=quiet)
    global _run
    _run = ctx.obj

    # Configure logging as early as possible
    _setup_logging()

    # If no command is provided, run the default action (connect)
    if ctx.invoked_subcommand is None:
        _run_connect(ctx)


@cli.command()
@click.option(
    "--force",
    "-f",
    is_flag=True,
    help="Overwrite existing configuration / 覆盖现有配置",
)
@click.option("--username", help="Cpolar username / Cpolar 用户名")
@click.option("--server-user", help="Server username / 服务器用户名")
@click.option(
    "--ports", help="Ports to forward (comma-separated) / 转发端口（逗号分隔）"
)
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def init(ctx, force, username, server_user, ports):
    """Initialize configuration / 初始化配置

    With -a NAME, creates/reinitializes that account and switches to it
    / 配合 -a 可创建新账户并切换过去

    Re-initializing keeps the settings init does not ask about
    / 重新初始化会保留未询问的设置（如 tunnel.name、ssh.key_path）
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    skip_confirm = ctx.obj["skip_confirm"]

    # Re-initializing must not silently reset what init does not ask about
    # (tunnel.name, SSH key, base URL, language...): start from the old config
    existing = None
    if config_manager.config_exists():
        try:
            existing = config_manager.get_config()
        except ConfigError:
            existing = None

    # A new account derives its alias from its name; either way the alias
    # must be unique across accounts (host key trust model)
    if existing is not None:
        alias = existing.ssh_host_alias
    elif config_manager.account == DEFAULT_ACCOUNT:
        alias = "cpolar-server"
    else:
        alias = f"cpolar-{config_manager.account}"
    conflict = config_manager.find_alias_conflict(alias)
    if conflict:
        p.log_error(_("error.alias_conflict", alias=alias, other=conflict))
        # An account that does not exist yet cannot be given another alias
        owner = config_manager.account if existing is not None else conflict
        p.log_hint(_("hint.alias_conflict", account=owner))
        sys.exit(1)
    previous_current = read_current_account() or DEFAULT_ACCOUNT

    # Check existing config
    if config_manager.config_exists() and not force:
        if skip_confirm:
            p.log_warn(_("warning.config_exists_skip"))
            return
        elif not p.confirm(_("warning.config_exists"), default=False):
            p.outro_cancel(_("warning.config_cancelled"))
            return

    p.intro(_("prompts.setup_title"))

    # Verify credentials against a custom base_url when re-initializing
    base_url = existing.base_url if existing is not None else None

    # Step 1: Cpolar Account (username + password + verification)
    p.step(_("prompts.step_account"))

    while True:
        # Get username
        if username:
            p.log_success(_("prompts.username_set", username=username))
        else:
            username = p.text(_("cli.enter_username"), required=True)
            if username is None:
                p.outro_cancel(_("prompts.cancelled"))
                return
            p.log_success(_("prompts.username_set", username=username))

        # Get password
        password = p.password(_("cli.enter_password"))
        if password:
            p.log_success(_("prompts.password_set"))

            # Verify credentials
            p.spinner_message(_("prompts.verifying_account"))
            try:
                verified = _verify_cpolar_credentials(
                    username, password, base_url=base_url
                )
                if verified:
                    p.spinner_done(_("prompts.account_verified"))
                    break
                else:
                    p.spinner_done(_("prompts.account_invalid"), success=False)
                    p.log_error(_("auth.login_failed"))
                    # Reset username to allow re-entry
                    username = None
                    continue
            except NetworkError as e:
                p.spinner_done(_("prompts.network_warning"), success=False)
                p.log_warn(_("error.network", error=str(e)))
                # Network error - allow to continue without verification
                break
        else:
            p.log_info(_("prompts.password_skipped"))
            break

    # Step 2: Server Configuration
    p.step(_("prompts.step_server"))
    if server_user:
        p.log_success(_("prompts.server_user_set", user=server_user))
    else:
        server_user = p.text(_("cli.enter_server_user"), required=True)
        if server_user is None:
            p.outro_cancel(_("prompts.cancelled"))
            return
        p.log_success(_("prompts.server_user_set", user=server_user))

    # Parse ports
    if ports:
        try:
            ports_list = [int(pt.strip()) for pt in ports.split(",")]
        except ValueError:
            p.log_error(_("warning.invalid_port_format"))
            sys.exit(1)
    else:
        while True:
            ports_input = p.text(_("cli.enter_ports"), default="8888,6666")
            if ports_input is None:
                p.outro_cancel(_("prompts.cancelled"))
                return
            try:
                ports_list = [int(pt.strip()) for pt in ports_input.split(",")]
                break
            except ValueError:
                p.log_error(_("warning.invalid_port_format"))
    p.log_success(_("prompts.ports_set", ports=", ".join(str(pt) for pt in ports_list)))

    # Step 3: Connection Options
    p.step(_("prompts.step_options"))
    if skip_confirm:
        auto_connect = True
    else:
        auto_connect = p.confirm(_("cli.auto_connect"), default=True)
    yes_no = _("prompts.yes") if auto_connect else _("prompts.no")
    p.log_success(_("prompts.auto_connect_set", enabled=yes_no))

    # Show summary
    password_status = _("prompts.yes") if password else _("prompts.no")
    labels = [
        _("label.username") + ":",
        _("label.password") + ":",
        _("label.server_user") + ":",
        _("label.ports") + ":",
        _("label.auto_connect") + ":",
    ]
    max_width = max(_display_width(label) for label in labels)

    summary = f"""\
{_pad_label(_('label.username') + ':', max_width)} {username}
{_pad_label(_('label.password') + ':', max_width)} {password_status}
{_pad_label(_('label.server_user') + ':', max_width)} {server_user}
{_pad_label(_('label.ports') + ':', max_width)} {", ".join(str(pt) for pt in ports_list)}
{_pad_label(_('label.auto_connect') + ':', max_width)} {yes_no}"""
    p.note(summary, _("prompts.summary_config"))

    # Create configuration and store password
    config_data = existing.model_dump() if existing is not None else {}
    config_data.update(
        {
            "username": username,
            "server_user": server_user,
            "ports": ports_list,
            "auto_connect": auto_connect,
            "ssh_host_alias": alias,
        }
    )

    try:
        config_manager.create_config(config_data)
        if password:
            config_manager.set_password(username, password)
        if existing is not None:
            p.log_info(_("info.init_kept_settings", account=config_manager.account))

        # A freshly initialized account is almost certainly the one to use
        if config_manager.account != previous_current:
            write_current_account(config_manager.account)
            p.log_success(_("info.account_switched", name=config_manager.account))

        p.log("")
        p.log_info(_("info.env_password_tip"))
        p.log_info(_("cli.config_saved_path", path=config_manager.config_path))

        command = _connect_command(config_manager.account)
        p.outro(_("prompts.setup_complete", command=command))

    except ConfigError as e:
        p.log_error(_("error.config_create_failed", error=e))
        sys.exit(1)


@cli.group()
@click.help_option("--help", "-h", help="Show help / 显示帮助")
def config():
    """Configuration management / 配置管理"""
    pass


@config.command("get")
@click.argument("key", metavar="KEY")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_get(ctx, key):
    """Get configuration value / 读取配置项

    KEY: dot-notation, e.g. `server.user` / 点号路径，如 `server.user`
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    try:
        value = config_manager.get(key)
        p.log(f"{key}: {_display_value(value)}")
    except KeyError:
        p.log_error(_("error.config_key_not_found", key=key))
        sys.exit(1)
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@config.command("set")
@click.argument("key", metavar="KEY")
@click.argument("value", metavar="VALUE")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_set(ctx, key, value):
    """Set configuration value / 写入配置项

    KEY: dot-notation, e.g. `server.ports` / 点号路径，如 `server.ports`
    VALUE: string; ports accept comma list / 字符串；端口可用逗号分隔
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    skip_confirm = ctx.obj["skip_confirm"]

    try:
        # Get current value for comparison
        try:
            current_value = config_manager.get(key)
        except (KeyError, ConfigError):
            current_value = None

        # Show change summary
        if not skip_confirm:
            labels = [
                _("label.key") + ":",
                _("label.current") + ":",
                _("label.new") + ":",
            ]
            max_width = max(_display_width(label) for label in labels)

            summary = f"""\
{_pad_label(_('label.key') + ':', max_width)} {key}
{_pad_label(_('label.current') + ':', max_width)} {_display_value(current_value)}
{_pad_label(_('label.new') + ':', max_width)} {value}"""
            p.note(summary, _("prompts.summary_change"))

            if not p.confirm(_("prompts.confirm_change"), default=True):
                p.outro_cancel(_("prompts.cancelled"))
                return

        config_manager.set(key, value)
        new_value = config_manager.get(key)
        # Report what was stored where it differs from what was typed: a
        # blank optional value means unset, text is trimmed or normalized
        if new_value is None:
            shown = _display_value(None)
        elif isinstance(new_value, str):
            shown = new_value
        else:
            shown = value
        p.log_success(_("cli.config_updated", key=key, value=shown))
        _note_config_side_effects(p, config_manager, key, current_value, new_value)
    except KeyError:
        p.log_error(_("error.config_key_not_found", key=key))
        sys.exit(1)
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@config.command("unset")
@click.argument("key", metavar="KEY")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_unset(ctx, key):
    """Clear an optional configuration value / 清除可选配置项

    KEY: e.g. `tunnel.name` (back to automatic tunnel selection)
    / 如 `tunnel.name`（恢复自动选择隧道）
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    try:
        old_value = config_manager.get(key)
        config_manager.unset(key)
        p.log_success(_("cli.config_unset", key=key))
        _note_config_side_effects(p, config_manager, key, old_value, None)
    except KeyError:
        p.log_error(_("error.config_key_not_found", key=key))
        sys.exit(1)
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@config.command("edit")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_edit(ctx):
    """Edit configuration file / 编辑配置文件"""
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    try:
        config_manager.edit()
        p.log_success(_("info.config_opened"))
    except ConfigError as e:
        p.log_error(_("error.config_edit_failed", error=e))
        sys.exit(1)


@config.command("show")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_show(ctx):
    """Show current configuration / 显示当前配置"""
    config_manager = _get_config_manager(ctx)
    output_format = ctx.obj["output_format"]
    p: Prompts = ctx.obj["prompts"]

    try:
        data = config_manager.get_display_data()

        if output_format == "json":
            print(json.dumps(data, indent=2))
        else:
            from rich.table import Table

            table = Table(
                title=_("config.title"), show_header=True, header_style="bold magenta"
            )
            table.add_column(_("config.column_setting"), style="cyan", width=20)
            # A value that does not fit goes on to the next line; the
            # default would cut a long path short with "…"
            table.add_column(_("config.column_value"), style="white", overflow="fold")

            # Add rows
            yes_no = _("prompts.yes") if data["auto_connect"] else _("prompts.no")
            lang_display = (
                _("config.language")
                + ": "
                + ("中文" if data["language"] == "zh" else "English")
            )

            # Values are free-form text: escape them so "[...]" is not
            # read as Rich markup
            table.add_row(_("config.account"), escape(config_manager.account))
            table.add_row(_("config.username"), escape(data["username"]))
            table.add_row(_("config.base_url"), escape(data["base_url"]))
            table.add_row(
                _("config.tunnel_name"),
                escape(data["tunnel_name"] or _("config.tunnel_name_auto")),
            )
            table.add_row(_("config.server_user"), escape(data["server_user"]))
            table.add_row(_("config.ports"), ", ".join(str(p) for p in data["ports"]))
            table.add_row(_("config.auto_connect"), yes_no)
            table.add_row(_("config.ssh_key_path"), escape(data["ssh_key_path"]))
            table.add_row(_("config.ssh_host_alias"), escape(data["ssh_host_alias"]))
            table.add_row(_("config.ssh_key_size"), f"{data['ssh_key_size']} bits")
            table.add_row(_("config.log_level"), data["log_level"])
            table.add_row(
                _("config.language"), "中文" if data["language"] == "zh" else "English"
            )

            console.print(table)

            # Password status
            status_key = f"config.password_{data['password_status']}"
            console.print(f"\n{_('config.password_status')}: {_(status_key)}")
            console.print(f"{_('config.config_dir')}: {escape(data['config_dir'])}")

    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        p.log_hint(_("info.run_init", account=config_manager.account))
        sys.exit(1)


@config.command("path")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_path(ctx):
    """Show config and logs path / 显示配置与日志路径"""
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    p.log(f"{_('config.config_file')}: {config_manager.config_path}")
    p.log(f"{_('config.logs_dir')}: {config_manager.logs_path}")


@config.command("set-password")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_set_password(ctx):
    """Store the cpolar password / 保存 cpolar 密码

    Asks for the password alone (the input is hidden) and checks it with
    cpolar before storing it: for a password that was never stored, was
    changed on cpolar's side, or whose file cannot be read
    / 只询问密码（输入不回显），先向 cpolar 校验再保存：
    用于从未保存过密码、在 cpolar 那边改过密码、或密码文件读不出来的情况
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]

    if not config_manager.config_exists():
        p.log_error(_("cli.no_config", account=config_manager.account))
        sys.exit(1)
    try:
        config = config_manager.get_config()
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)

    password = p.password(_("cli.enter_password"))
    if password is None:
        p.outro_cancel(_("prompts.cancelled"))
        return
    if not password:
        p.log_error(_("error.password_empty"))
        sys.exit(1)

    # Checked with the login the account uses. A password that cpolar
    # rejects is not stored: it would replace one that may still work, and
    # every later connection would fail on it
    p.spinner_message(_("prompts.verifying_account"))
    try:
        verified = _verify_cpolar_credentials(
            config.username, password, base_url=config.base_url
        )
    except NetworkError as e:
        # Being offline is no reason to refuse (`init` stores it then as
        # well), but the user is told that nobody checked
        p.spinner_done(_("prompts.network_warning"), success=False)
        p.log_warn(str(e))
        verified = None
    else:
        if not verified:
            p.spinner_done(_("prompts.account_invalid"), success=False)
            p.log_error(_("error.password_rejected", username=config.username))
            sys.exit(1)
        p.spinner_done(_("prompts.account_verified"))

    try:
        config_manager.set_password(config.username, password)
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)

    if verified is None:
        p.log_warn(_("warning.password_stored_unverified"))
    else:
        p.log_success(_("info.password_stored", account=config_manager.account))
    if os.environ.get("CPOLAR_PASSWORD"):
        p.log_warn(_("warning.env_password_overrides"))


@config.command("clear-password")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_clear_password(ctx):
    """Clear stored password / 清除已存密码"""
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    try:
        config = config_manager.get_config()
        cleared = config_manager.clear_password(config.username)
        if cleared:
            p.log_success(_("info.password_cleared"))
        else:
            p.log_warn(_("warning.no_password"))
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@config.command("clear-hostkey")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def config_clear_hostkey(ctx):
    """Clear stored server host key / 清除已存的服务器主机密钥"""
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    try:
        cleared = config_manager.clear_host_keys()
        if cleared:
            p.log_success(_("info.hostkey_cleared"))
        else:
            p.log_warn(_("warning.no_hostkey"))
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@cli.command("use")
@click.argument("name", metavar="NAME")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def use_account(ctx, name):
    """Switch current account / 切换当前账户"""
    p: Prompts = ctx.obj["prompts"]
    try:
        validate_account_name(name)
        config_manager = ConfigManager()
        config_manager.ensure_migrated()
        accounts = {a["name"] for a in config_manager.list_accounts()}
        if name not in accounts:
            p.log_error(_("error.account_not_found", name=name))
            if accounts:
                p.log_info(
                    _("info.available_accounts", names=", ".join(sorted(accounts)))
                )
            sys.exit(1)
        write_current_account(name)
        p.log_success(_("info.account_switched", name=name))
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@cli.group("account")
@click.help_option("--help", "-h", help="Show help / 显示帮助")
def account_group():
    """Account management / 账户管理"""
    pass


@account_group.command("list")
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def account_list(ctx):
    """List accounts / 列出账户"""
    output_format = ctx.obj["output_format"]
    p: Prompts = ctx.obj["prompts"]
    config_manager = ConfigManager()
    config_manager.ensure_migrated()
    accounts = config_manager.list_accounts()

    if output_format == "json":
        print(json.dumps(accounts, indent=2))
        return

    if not accounts:
        p.log_info(_("info.no_accounts"))
        return

    from rich.table import Table

    table = Table(
        title=_("account.list_title"), show_header=True, header_style="bold magenta"
    )
    table.add_column(_("account.column.name"), style="cyan")
    table.add_column(_("account.column.username"), style="white")
    table.add_column(_("account.column.alias"), style="white")
    table.add_column(_("account.column.current"), justify="center")
    for info in accounts:
        # Raw file contents: a hand-edited config may hold null or a number
        table.add_row(
            escape(info["name"]),
            escape(str(info["username"] or "")),
            escape(str(info["ssh_host_alias"] or "")),
            "✓" if info["is_current"] else "",
        )
    console.print(table)


# `use` lives at top level; give its natural companion the same treatment
cli.add_command(account_list, "list")


@account_group.command("remove")
@click.argument("name", metavar="NAME")
@click.option(
    "-y", "--yes", "yes_flag", is_flag=True, help="Skip confirmation / 跳过确认"
)
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def account_remove(ctx, name, yes_flag):
    """Remove an account / 删除账户"""
    p: Prompts = ctx.obj["prompts"]
    skip = yes_flag or ctx.obj["skip_confirm"]
    try:
        validate_account_name(name)
        config_manager = ConfigManager()
        config_manager.ensure_migrated()
        existing = {a["name"] for a in config_manager.list_accounts()}
        if name not in existing:
            p.log_error(_("error.account_not_found", name=name))
            sys.exit(1)

        if not skip and not p.confirm(
            _("account.confirm_remove", name=name), default=False
        ):
            p.outro_cancel(_("prompts.cancelled"))
            return

        # Clean the account's Host block before its config disappears
        try:
            account_cm = ConfigManager(account=name)
            cfg = account_cm.get_config()
            SSHManager(
                cfg, known_hosts_path=account_cm.known_hosts_file
            ).remove_host_block()
        except (ConfigError, SSHError) as e:
            p.log_warn(_("warning.hostblock_cleanup_skipped", error=e))

        config_manager.remove_account(name)

        # Fall back if the current account was removed
        if (read_current_account() or DEFAULT_ACCOUNT) == name:
            if (config_manager.accounts_dir / DEFAULT_ACCOUNT).is_dir():
                write_current_account(DEFAULT_ACCOUNT)
            else:
                current_file = config_manager.config_dir / "current"
                if current_file.exists():
                    current_file.unlink()

        p.log_success(_("account.removed", name=name))
    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@cli.command("language")
@click.argument("lang", metavar="LANG", type=click.Choice(["zh", "en"]))
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def set_language(ctx, lang):
    """Set interface language / 设置界面语言

    LANG: zh/en / 语言：zh/en
    """
    config_manager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]

    # Normalize language code
    lang_code = "zh" if lang == "zh" else "en"
    lang_name = "中文" if lang_code == "zh" else "English"

    try:
        # Load config
        config = config_manager.get_config()

        # Update language
        config.language = lang_code
        config_manager.save_config(config)

        # Apply immediately
        from .i18n import Language, set_language

        set_language(Language.ZH if lang_code == "zh" else Language.EN)

        # Show success message in new language
        if lang_code == "zh":
            p.log_success(f"界面语言已设置为 {lang_name}")
            p.log_info("重新运行命令以使用新语言")
        else:
            p.log_success(f"Interface language set to {lang_name}")
            p.log_info("Restart the command to use the new language")

    except ConfigError as e:
        p.log_error(_("error.config", error=e))
        sys.exit(1)


@cli.command("doctor")
@click.option(
    "--no-ssh",
    is_flag=True,
    help="Do not open an SSH connection to the server / 不实际连接服务器的 SSH",
)
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def doctor_cmd(ctx, no_ssh):
    """Diagnose connection issues / 诊断连接问题

    The last checks open an SSH connection to the server and try to log in
    (nothing is changed there or here); --no-ssh leaves them out
    / 最后几项会实际连一次服务器的 SSH 并尝试登录（两边都不做任何改动），
    --no-ssh 可以跳过
    """
    from .doctor import Doctor

    doctor = Doctor(
        config_manager=_get_config_manager(ctx),
        log_file=_log_file(),
        try_ssh=not no_ssh,
    )
    if ctx.obj["output_format"] == "json":
        # For scripts: the findings, and nothing else on the output
        doctor.diagnose()
        print(json.dumps(doctor.to_dict(), indent=2))
        success = not doctor.has_error
    else:
        success = doctor.run()

    if not success:
        sys.exit(1)


@cli.command("status")
@account_option
@click.help_option("--help", "-h", help="Show help / 显示帮助")
@click.pass_context
def status_cmd(ctx):
    """Show tunnel & SSH status (no connection) / 显示隧道与 SSH 状态（不连接）"""
    from rich.panel import Panel
    from rich.table import Table

    config_manager: ConfigManager = _get_config_manager(ctx)
    p: Prompts = ctx.obj["prompts"]
    output_format = ctx.obj["output_format"]

    if not config_manager.config_exists():
        if output_format == "json":
            print(json.dumps({"error": "config_not_found"}))
        else:
            p.log_warn(_("cli.no_config", account=config_manager.account))
        sys.exit(1)

    def _output_json(config, tunnel_info=None, online=False, error=None):
        """Output status as JSON"""
        data = {
            "status": "online" if online else "offline",
            "account": config_manager.account,
            "tunnel": None,
            "config": {
                "username": config.username,
                "server_user": config.server_user,
                "ssh_alias": config.ssh_host_alias,
                "ssh_key": os.path.expanduser(config.ssh_key_path),
                "auto_connect": config.auto_connect,
                "ports": config.ports,
            },
        }
        if tunnel_info:
            data["tunnel"] = tunnel_info.to_dict()
        if error:
            data["error"] = str(error)
        print(json.dumps(data, indent=2))

    def _render(
        config,
        tunnel_info=None,
        local_only=False,
        reason_msg: Optional[str] = None,
        tunnel_state: Optional[str] = None,
    ):
        mode = _("status.mode.remote") if not local_only else _("status.mode.local")
        title = _("status.title")
        if reason_msg and local_only:
            # Error text and tunnel names may contain "[...]"
            console.print(Panel.fit(escape(reason_msg), style="yellow", title=title))
        else:
            console.print(
                Panel.fit(
                    mode, style=("green" if not local_only else "yellow"), title=title
                )
            )

        table = Table(show_header=True, header_style="bold magenta")
        table.add_column(_("status.column.field"), style="cyan", width=22)
        # Folded, not cut short: see `config show`
        table.add_column(_("status.column.value"), style="white", overflow="fold")
        table.add_row(_("status.field.account"), escape(config_manager.account))
        if tunnel_info is not None:
            table.add_row(_("status.field.tunnel_name"), escape(tunnel_info.name))
            table.add_row(_("status.field.tunnel"), escape(tunnel_info.url))
            table.add_row(_("status.field.host"), escape(tunnel_info.hostname))
            table.add_row(_("status.field.port"), str(tunnel_info.port))
        else:
            # Without a login nothing is known of the tunnel. After one, the
            # caller says what was found: the user is not sent off to look
            # at a password that is in order
            table.add_row(
                _("status.field.tunnel"), tunnel_state or _("status.tunnel.unknown")
            )
            table.add_row(_("status.field.host"), "-")
            table.add_row(_("status.field.port"), "-")
        table.add_row(_("status.field.ssh_alias"), escape(config.ssh_host_alias))
        table.add_row(
            _("status.field.ssh_key"),
            escape(os.path.expanduser(config.ssh_key_path)),
        )
        yes_no = _("prompts.yes") if config.auto_connect else _("prompts.no")
        table.add_row(_("status.field.auto_connect"), yes_no)
        table.add_row(
            _("status.field.forward_ports"), ",".join(str(p) for p in config.ports)
        )
        console.print(table)

    try:
        config = config_manager.get_config()
        try:
            password = config_manager.get_password(config.username)
        except PasswordFileError as e:
            # A password file that cannot be read. As without a password,
            # what is known locally is shown, under the reason
            if output_format == "json":
                _output_json(config, online=False, error=f"password_unreadable: {e}")
            else:
                _render(config, tunnel_info=None, local_only=True, reason_msg=str(e))
            return
        if not password:
            # 无密码：离线展示
            if output_format == "json":
                _output_json(config, online=False, error="auth_missing")
            else:
                _render(
                    config,
                    tunnel_info=None,
                    local_only=True,
                    reason_msg=_("status.auth_missing"),
                )
            return

        # 有密码：尝试在线获取
        auth = CpolarAuth(config_manager)
        try:
            if output_format != "json":
                with console.status(f"[yellow]{_('auth.csrf_token')}[/yellow]"):
                    session = auth.login()
                with console.status(f"[yellow]{_('tunnel.fetching')}[/yellow]"):
                    tunnel_info = TunnelManager(
                        session, config.base_url
                    ).get_tunnel_info(config.tunnel_name)
            else:
                session = auth.login()
                tunnel_info = TunnelManager(session, config.base_url).get_tunnel_info(
                    config.tunnel_name
                )

            if output_format == "json":
                _output_json(config, tunnel_info=tunnel_info, online=True)
            else:
                _render(config, tunnel_info=tunnel_info, local_only=False)
                _warn_ambiguous_tunnel(p, tunnel_info, config_manager.account)
        except AuthenticationError as e:
            if output_format == "json":
                _output_json(config, online=False, error=f"auth_failed: {e}")
            else:
                _render(
                    config,
                    tunnel_info=None,
                    local_only=True,
                    reason_msg=_("status.auth_failed", error=str(e)),
                )
        except TunnelNotFoundError as e:
            if output_format == "json":
                _output_json(config, online=False, error=f"tunnel_not_found: {e}")
            else:
                _render(
                    config,
                    tunnel_info=None,
                    local_only=True,
                    reason_msg=str(e),
                    tunnel_state=_("status.tunnel.not_online"),
                )
                _print_remedy(p, e, config_manager.account)
        except TunnelError as e:
            # The dashboard answered and could not be read (a session that
            # expired, an address that makes no sense): not the network
            if output_format == "json":
                _output_json(config, online=False, error=f"tunnel_failed: {e}")
            else:
                _render(
                    config,
                    tunnel_info=None,
                    local_only=True,
                    reason_msg=_("status.tunnel_failed", error=str(e)),
                    tunnel_state=_("status.tunnel.not_read"),
                )
        except NetworkError as e:
            if output_format == "json":
                _output_json(config, online=False, error=f"network_failed: {e}")
            else:
                _render(
                    config,
                    tunnel_info=None,
                    local_only=True,
                    reason_msg=_("status.network_failed", error=str(e)),
                    tunnel_state=_("status.tunnel.not_read"),
                )
        finally:
            try:
                auth.logout()
            except Exception:
                pass

    except ConfigError as e:
        if output_format == "json":
            print(json.dumps({"error": str(e)}))
        else:
            p.log_error(_("error.config", error=e))
        sys.exit(1)


def main():
    """Entry point for the CLI.

    The commands deal with the errors they expect. What is left is a fault
    of this program, and ends here instead of in a traceback on the screen
    (click has dealt with usage errors and Ctrl-C by then). Tests call
    `cli` and go around this: there, such an error is to fail the test.
    """
    try:
        cli()
    except Exception as e:
        _report_internal_error(e)
        sys.exit(1)


if __name__ == "__main__":
    main()
