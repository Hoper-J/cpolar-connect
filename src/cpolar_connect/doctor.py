"""
Diagnostic tool for Cpolar Connect
"""

import functools
import logging
import os
import platform
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from .auth import CpolarAuth
from .config import ConfigManager
from .exceptions import (
    AuthenticationError,
    ConfigError,
    HostKeyChangedError,
    KeyFileTooOpenError,
    NetworkError,
    PasswordFileError,
    SSHError,
    TunnelError,
    TunnelNameNotFoundError,
    TunnelNotFoundError,
)
from .i18n import _
from .ssh import (
    AliasHostKeyPolicy,
    SSHManager,
    load_private_key,
    offers_password_login,
    require_key_file_ssh_accepts,
)
from .tunnel import TunnelInfo, TunnelManager, selection_warnings

console = Console()
logger = logging.getLogger(__name__)

# How long the dashboard is given to answer the network check, in seconds
_NETWORK_TIMEOUT = 5

# What to do about a failed check: a line of advice, and the commands that go
# with it. Shown below the results, each command on a line of its own: in a
# table cell it would be broken up between the borders, and could not be copied
Advice = Tuple[str, List[str]]

# The checks, by the names `doctor -f json` reports them under. Scripts go by
# these names, so they are not translated and do not change; what people read
# is the message "doctor.check.<name>". Their order here is the order of the
# rows in the results, on every run
CHECKS = (
    "config",
    "password",
    "network",
    "ssh_key",
    "ssh_public_key",
    "ssh_config",
    "host_key",
    "ssh_command",
    "cpolar_auth",
    "tunnel",
    "tunnel_selection",
    "tunnel_dns",
    "ssh_server",
    "ssh_login",
)
# Not a check of its own: what there is to say about the choice of tunnel. It
# has a row for each such finding, and none when there is nothing to say
SELECTION = "tunnel_selection"

# How a check can end
OK = "ok"
WARNING = "warning"  # connecting can work as things are, but the user should know
ERROR = "error"  # connecting cannot work as things are
SKIPPED = (
    "skipped"  # not made: it lacks what another check did not find, or was left out
)


@dataclass(frozen=True)
class CheckResult:
    """What a check found.

    Read by the names of its fields, never by their position: what a result
    holds has changed before, and code that takes it apart as a tuple goes on
    reading the wrong field without a word.
    """

    id: str  # one of CHECKS
    status: str  # OK, WARNING, ERROR or SKIPPED
    name: str  # for people, in the language of the interface
    message: str  # what was found; what to do about it is the advice
    advice: Tuple[Advice, ...] = ()


def _check(check_id: str):
    """Make a method of the Doctor one of its checks, by the name it is
    reported under (one of CHECKS).

    A check deals with what it expects to be wrong with the user's setup,
    and says so in its own words. Anything else that is raised in it is a
    fault of this program. That is neither passed off as a finding about
    the setup nor allowed to end the diagnosis: the check is reported as
    not completed, the traceback goes to the log, and the checks that
    follow are run as usual. This is the one place that catches Exception.
    """

    def decorate(check):
        @functools.wraps(check)
        def run(self, *args, **kwargs):
            try:
                return check(self, *args, **kwargs)
            except Exception:
                # CRITICAL: written whatever log level the account has set,
                # since the user is told to look for it there
                logger.critical(
                    "doctor: check %r did not complete", check_id, exc_info=True
                )
                self.add_check(
                    check_id,
                    ERROR,
                    _("doctor.internal_error"),
                    advice=self._advice_internal_error(),
                )
                return False

        return run

    return decorate


class Doctor:
    """Diagnose connection problems"""

    def __init__(
        self,
        config_manager=None,
        log_file: Optional[str] = None,
        try_ssh: bool = True,
    ):
        """Initialize doctor with the (account-resolved) config manager

        Args:
            log_file: Where this run's log goes, to send the user there for
                the details of an internal error
            try_ssh: False leaves out the checks that open an SSH connection
                to the server (`doctor --no-ssh`)
        """
        self.config_manager = config_manager or ConfigManager()
        self.log_file = log_file
        self.try_ssh = try_ssh
        # What the checks found, in the order they reported it
        self._results: List[CheckResult] = []
        # The tunnel to try the SSH connection on: found, and its name resolves
        self.tunnel: Optional[TunnelInfo] = None
        # Whether the SSH connection itself was tried, and the server reached
        self.ssh_tested = False
        # The spinner of a run, to say next to it what is being waited for
        self._status = None

    def _progress(self, text: str) -> None:
        """Say what is being waited for.

        Some checks wait for the network, up to their time limits (the name
        lookup has none); a screen that stays as it is looks like a program
        that hangs. Shown next to the spinner of a run, on a terminal only:
        nothing of it ends up in a pipe or a log file.
        """
        if self._status is not None:
            self._status.update(f"[yellow]{escape(text)}[/yellow]")

    def add_check(
        self,
        check_id: str,
        status: str,
        message: str = "",
        advice: Optional[List[Advice]] = None,
    ) -> None:
        """Report what a check found.

        A check has one result, and one row in the results: reporting again
        replaces what it reported before (a fault of the program after a
        first finding, say). The findings about the choice of tunnel are
        the exception, each of them stands.

        Args:
            check_id: One of CHECKS
            status: OK, WARNING, ERROR or SKIPPED
            message: What was found; what to do about it is the advice
            advice: What to do about a check that is not OK
        """
        if check_id not in CHECKS:
            raise ValueError(f"not a check: {check_id!r}")
        result = CheckResult(
            check_id,
            status,
            _(f"doctor.check.{check_id}"),
            message,
            tuple(advice or ()),
        )
        if check_id != SELECTION:
            self._results = [r for r in self._results if r.id != check_id]
        self._results.append(result)

    def skip(self, check_id: str, reason: str) -> None:
        """Report a check that was not made, with what it lacked.

        Not a finding: it counts neither as an error nor as a warning.
        """
        self.add_check(check_id, SKIPPED, reason)

    @property
    def checks(self) -> List[CheckResult]:
        """The results in the order they are shown in: that of CHECKS,
        whatever order the checks were made in."""
        return sorted(self._results, key=lambda result: CHECKS.index(result.id))

    @property
    def has_error(self) -> bool:
        return any(result.status == ERROR for result in self._results)

    @property
    def has_warning(self) -> bool:
        return any(result.status == WARNING for result in self._results)

    @property
    def result(self) -> str:
        """The diagnosis in a word, as `doctor -f json` reports it."""
        if self.has_error:
            return "errors"
        if self.has_warning:
            return "warnings"
        return "ok"

    @property
    def advice(self) -> List[Advice]:
        """What to do about the checks that are not OK, in their order."""
        given: List[Advice] = []
        for result in self.checks:
            for text, commands in result.advice:
                # Several checks can end in the same advice: given once
                if any(text == said for said, _commands in given):
                    continue
                # Two findings can lead to one command, each for a reason
                # of its own: both reasons are given, the command stands
                # once, under the first
                listed = [command for _text, said in given for command in said]
                given.append(
                    (text, [command for command in commands if command not in listed])
                )
        return given

    def to_dict(self) -> Dict[str, Any]:
        """The diagnosis as `doctor -f json` prints it.

        Scripts go by `result`, and by the `id` and `status` of a check;
        `name`, `message` and the advice are for people, and follow the
        language of the interface.
        """
        return {
            "account": self.config_manager.account,
            "result": self.result,
            "ssh_tested": self.ssh_tested,
            "checks": [
                {
                    "id": result.id,
                    "status": result.status,
                    "name": result.name,
                    "message": result.message,
                }
                for result in self.checks
            ],
            "advice": [
                {"text": text, "commands": commands} for text, commands in self.advice
            ],
        }

    def _advice_init(self) -> Advice:
        return (
            _("doctor.recommend.run_init"),
            [_("doctor.cmd.init", account=self.config_manager.account)],
        )

    def _advice_password(self) -> List[Advice]:
        """The two ways to provide the cpolar password, the lasting one first."""
        if platform.system() == "Windows":
            # PowerShell and cmd each set a variable in their own way
            for_this_session = (
                _("doctor.recommend.password_env_windows"),
                [_("doctor.cmd.password.powershell"), _("doctor.cmd.password.win")],
            )
        else:
            for_this_session = (
                _("doctor.recommend.password_env"),
                [_("doctor.cmd.password.unix")],
            )
        return [
            (
                _("doctor.recommend.save_password"),
                [_("doctor.cmd.set_password", account=self.config_manager.account)],
            ),
            for_this_session,
        ]

    def _advice_network(self) -> Advice:
        """What to try when the dashboard does not answer: commands for its
        own address. One that gets an answer elsewhere proves nothing."""
        url = self.config_manager.get_config().base_url
        if platform.system() == "Windows":
            # In Windows PowerShell `curl` is an alias of another command
            commands = [_("doctor.cmd.network.curl_windows", url=url)]
        else:
            commands = [_("doctor.cmd.network.curl", url=url)]
        try:
            host = urlparse(url).hostname
        except ValueError:
            host = None  # the setting is free text
        if host:
            commands.append(_("doctor.cmd.network.ping", host=host))
        return (_("doctor.recommend.check_network"), commands)

    def _advice_credentials(self) -> List[Advice]:
        """What to do about a login that cpolar rejected: try it at the
        dashboard the account uses, then put right whichever of the two was
        wrong. The username first: the password is checked with it when it
        is stored."""
        account = self.config_manager.account
        url = self.config_manager.get_config().base_url
        check = (_("doctor.recommend.check_credentials", url=url), [])
        username = (
            _("doctor.recommend.fix_username"),
            [_("doctor.cmd.set_username", account=account)],
        )
        if os.environ.get("CPOLAR_PASSWORD"):
            # That one is used: storing another would change nothing
            return [check, username, (_("doctor.recommend.fix_env_password"), [])]
        return [
            check,
            username,
            (
                _("doctor.recommend.reenter_credentials"),
                [_("doctor.cmd.set_password", account=account)],
            ),
        ]

    def _advice_tunnel_name(self) -> Advice:
        return (
            _("doctor.recommend.pick_tunnel"),
            [_("hint.set_tunnel_name_command", account=self.config_manager.account)],
        )

    def _advice_server(self) -> List[Advice]:
        """What to do on the server when its tunnel is not online. What a
        command is for is said by the line above it, not by a comment after
        it: the commands are copied to a prompt as they stand."""
        return [
            (
                _("doctor.recommend.check_server"),
                [_("doctor.cmd.server.status"), _("doctor.cmd.server.start")],
            ),
            (_("doctor.recommend.manual_tunnel"), [_("doctor.cmd.server.tunnel")]),
        ]

    def _advice_internal_error(self) -> List[Advice]:
        if self.log_file is None:
            return []
        return [(_("doctor.recommend.internal_error", log=self.log_file), [])]

    def _advice_ssh_client(self) -> Advice:
        if platform.system() == "Windows":
            return (
                _("doctor.recommend.install_ssh_windows"),
                [_("doctor.cmd.ssh.windows")],
            )
        return (_("doctor.recommend.install_ssh"), [])

    @_check("config")
    def check_config(self) -> bool:
        """Check configuration"""
        try:
            if not self.config_manager.config_exists():
                self.add_check(
                    "config",
                    ERROR,
                    _("doctor.config.not_found"),
                    advice=[self._advice_init()],
                )
                return False

            config = self.config_manager.get_config()

            # Check required fields
            if not config.username:
                self.add_check("config", ERROR, _("doctor.config.no_username"))
                return False

            if not config.server_user:
                self.add_check("config", ERROR, _("doctor.config.no_server_user"))
                return False

            self.add_check("config", OK, _("doctor.config.valid"))
            return True

        except (ConfigError, OSError) as e:
            self.add_check("config", ERROR, str(e), advice=[self._advice_init()])
            return False

    @_check("password")
    def check_password(self) -> bool:
        """Check password availability"""
        try:
            config = self.config_manager.get_config()
            password = self.config_manager.get_password(config.username)

            if not password:
                # The connect flow stops at its first step without one
                self.add_check(
                    "password",
                    ERROR,
                    _("doctor.password.not_found"),
                    advice=self._advice_password(),
                )
                return False

            # get_password prefers CPOLAR_PASSWORD; report the actual source
            if not os.environ.get("CPOLAR_PASSWORD"):
                self.add_check("password", OK, _("doctor.password.found"))
            elif len(self.config_manager.list_accounts()) > 1:
                # The variable knows nothing of accounts: said to those who
                # have several
                self.add_check(
                    "password", WARNING, _("doctor.password.env_multi_account")
                )
            else:
                self.add_check("password", OK, _("doctor.password.env"))
            return True
        except PasswordFileError as e:
            # A password is stored and cannot be read: said in the connect
            # flow's words. Storing it again replaces the file
            self.add_check("password", ERROR, str(e), advice=self._advice_password())
            return False
        except (ConfigError, OSError) as e:
            self.add_check("password", ERROR, str(e))
            return False

    @_check("network")
    def check_network(self) -> bool:
        """Check that the cpolar dashboard can be reached from here.

        The address is the account's own (cpolar.base_url), the one that
        login and tunnel lookup go to. Another site of cpolar's says nothing
        about those.
        """
        self._progress(_("doctor.progress.network"))
        url = self.config_manager.get_config().base_url
        try:
            response = requests.get(url, timeout=_NETWORK_TIMEOUT)
        except requests.exceptions.Timeout:
            self.add_check(
                "network",
                ERROR,
                _("doctor.network.timeout", url=url, seconds=_NETWORK_TIMEOUT),
                advice=[self._advice_network()],
            )
            return False
        except requests.exceptions.RequestException as e:
            self.add_check(
                "network",
                ERROR,
                _("doctor.network.error", error=str(e)),
                advice=[self._advice_network()],
            )
            return False

        if response.status_code == 200:
            self.add_check("network", OK, _("doctor.network.ok"))
            return True
        # It answered: the network is in order, whatever the login makes
        # of that answer. A warning
        self.add_check(
            "network",
            WARNING,
            _("doctor.network.http_error", url=url, status=response.status_code),
            advice=[self._advice_network()],
        )
        return False

    @_check("cpolar_auth")
    def check_cpolar_auth(self) -> bool:
        """Check cpolar authentication and, with the session, the tunnel"""
        try:
            config = self.config_manager.get_config()
            password = self.config_manager.get_password(config.username)

            if not password:
                # Nothing to log in with, which the password check reports
                self.skip("cpolar_auth", _("doctor.skip.no_password"))
                return False

            self._progress(_("doctor.progress.login"))
            auth = CpolarAuth(self.config_manager)
            try:
                session = auth.login(config.username, password)
                self.add_check("cpolar_auth", OK, _("doctor.cpolar.auth_success"))
                self._check_tunnel(session, config)
            finally:
                # The session is this run's own: closed again, as the
                # connect flow closes its own (logout swallows its errors)
                auth.logout()

            return True

        except AuthenticationError as e:
            self.add_check(
                "cpolar_auth",
                ERROR,
                _("doctor.cpolar.auth_failed", error=str(e)),
                advice=self._advice_credentials(),
            )
            return False
        except NetworkError as e:
            # The dashboard did not answer: nothing wrong with the credentials
            self.add_check(
                "cpolar_auth", ERROR, str(e), advice=[self._advice_network()]
            )
            return False
        except ConfigError as e:
            self.add_check("cpolar_auth", ERROR, str(e))
            return False

    @_check("tunnel")
    def _check_tunnel(self, session, config) -> None:
        """Look the tunnel up on the dashboard, with the session of a login.

        What goes wrong there is told apart: only a tunnel that is not
        online is for the server to put right.
        """
        self._progress(_("doctor.progress.tunnel"))
        try:
            tunnel_info = TunnelManager(session, config.base_url).get_tunnel_info(
                config.tunnel_name
            )
        except TunnelNameNotFoundError as e:
            # Other tunnels are online: a wrong tunnel.name, or that
            # machine's cpolar is down (the message lists what is online).
            # Either way there is nothing to connect to: an error
            self.add_check(
                "tunnel",
                ERROR,
                str(e),
                advice=[self._advice_tunnel_name(), *self._advice_server()],
            )
            return
        except TunnelNotFoundError:
            self.add_check(
                "tunnel",
                ERROR,
                _("doctor.tunnel.not_found"),
                advice=self._advice_server(),
            )
            return
        except TunnelError as e:
            # The dashboard could not be read (a session that expired, an
            # address that makes no sense). Said as it is, and without the
            # advice to start cpolar on a server that may be running fine
            self.add_check("tunnel", ERROR, str(e))
            return
        except NetworkError as e:
            # The login had worked: it is not the authentication that failed
            self.add_check("tunnel", ERROR, str(e), advice=[self._advice_network()])
            return

        self.add_check("tunnel", OK, _("doctor.tunnel.found", url=tunnel_info.url))
        # Connecting works, to the tunnel that was picked: warnings
        for warning in selection_warnings(tunnel_info, self.config_manager.account):
            if warning.command:
                advice = (_("doctor.recommend.pick_tunnel"), [warning.command])
            else:
                advice = (warning.hint, [])
            self.add_check(SELECTION, WARNING, warning.text, advice=[advice])
        if self.check_tunnel_dns(tunnel_info):
            self.tunnel = tunnel_info

    @_check(SELECTION)
    def check_shared_login(self) -> bool:
        """Point out an account that cannot tell its machine from another's.

        Machines on one cpolar login are told apart by tunnel.name alone.
        Without one this account takes the first SSH tunnel there is,
        whichever machine's. While several tunnels are online that is
        reported anyway (selection_warnings), but while only one is, nothing
        warns and the account goes there. Said here without waiting for the
        day both machines are up; not said again if it was said already.

        Returns:
            False if the account was pointed out
        """
        try:
            config = self.config_manager.get_config()
            advice = self._advice_tunnel_name()
            already_advised = any(advice[0] == given for given, _c in self.advice)
            if config.tunnel_name is not None or already_advised:
                return True

            def login(account_config):
                # An e-mail address: capitals and blanks make no other login
                return (
                    account_config.username.strip().lower(),
                    account_config.base_url,
                )

            others = []
            for info in self.config_manager.list_accounts():
                if info["name"] == self.config_manager.account:
                    continue
                try:
                    other = ConfigManager(account=info["name"]).get_config()
                except ConfigError:
                    continue  # reported when that account is diagnosed
                if login(other) == login(config):
                    others.append(info["name"])
            if not others:
                return True

            # Connecting works, to whatever tunnel comes first: a warning
            self.add_check(
                SELECTION,
                WARNING,
                _("doctor.tunnel.shared_login", others=", ".join(others)),
                advice=[advice],
            )
            return False
        except (ConfigError, OSError) as e:
            # The accounts could not be compared: nothing that stands in
            # the way of a connection
            self.add_check(SELECTION, WARNING, str(e))
            return False

    @_check("tunnel_dns")
    def check_tunnel_dns(self, tunnel_info: TunnelInfo) -> bool:
        """Check that the tunnel's host name resolves on this network.

        Login and tunnel can be in order while connecting still fails: some
        networks (campus ones, say) do not resolve tunnel host names.
        """
        hostname = tunnel_info.hostname
        self._progress(_("doctor.progress.dns"))
        try:
            socket.getaddrinfo(hostname, tunnel_info.port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as e:
            self.add_check(
                "tunnel_dns",
                ERROR,
                _("doctor.tunnel_dns.failed", hostname=hostname, error=e),
                # Not the server's doing: nothing to run there
                advice=[(_("doctor.recommend.tunnel_dns"), [])],
            )
            return False
        self.add_check("tunnel_dns", OK, _("doctor.tunnel_dns.ok", hostname=hostname))
        return True

    @_check("ssh_server")
    def check_ssh_server(self, tunnel_info: TunnelInfo) -> bool:
        """Try the SSH connection itself, the way the connect flow tests it.

        Cpolar login, tunnel and name resolution can all be in order while
        connecting fails: nothing answers behind the tunnel, the server is
        not the one on record, or it does not know this machine's key yet.
        The connect flow's own test finds that out, and its findings are
        reported in its words.

        Nothing is changed by it: a host key that is not on record yet stays
        unrecorded. Whether to trust that server is for the first connection
        to settle, not for a diagnosis.

        Where the server does not accept the key yet, connecting begins by
        installing it. Whether that can work is found out as well
        (_first_connection): it is the difference between "connect once"
        and a connection that cannot come about as things are.

        Returns:
            True if the server was reached and accepts the key
        """
        account = self.config_manager.account
        self._progress(_("doctor.progress.ssh"))
        try:
            config = self.config_manager.get_config()
            known_hosts = self.config_manager.known_hosts_file
            on_record = AliasHostKeyPolicy(
                config.ssh_host_alias, known_hosts
            ).recorded_keys()
            manager = SSHManager(config, known_hosts_path=known_hosts)
            accepted = manager.test_ssh_connection(
                tunnel_info.hostname, tunnel_info.port, record_host_key=False
            )
            # Where the key is not accepted yet: (how, the server's logins)
            first = None if accepted else self._first_connection(manager, tunnel_info)
        except HostKeyChangedError as e:
            # Never played down. The advice names the harmless causes only
            advice = []
            if config.tunnel_name is None:
                # The tunnel is chosen anew on every run: with several
                # machines on one cpolar login it may just be another one
                advice.append(
                    (
                        _(
                            "doctor.recommend.host_key_other_machine",
                            tunnel=tunnel_info.name,
                        ),
                        [_("hint.set_tunnel_name_command", account=account)],
                    )
                )
            advice.append(
                (
                    _("doctor.recommend.clear_host_key"),
                    [_("doctor.cmd.clear_hostkey", account=account)],
                )
            )
            self.add_check("ssh_server", ERROR, str(e), advice=advice)
            return False
        except (ConfigError, SSHError) as e:
            # What is wrong, in the connect flow's words. Anything else
            # would be a fault of this program, and is not passed off as a
            # finding about the server
            self.add_check("ssh_server", ERROR, str(e))
            return False

        self.ssh_tested = True
        if on_record:
            self.add_check("ssh_server", OK, _("doctor.ssh_server.verified"))
        else:
            self.add_check("ssh_server", OK, _("doctor.ssh_server.reached"))

        if first is None:
            self.add_check("ssh_login", OK, _("doctor.ssh_login.accepted"))
            return True

        way, methods = first
        connect_once = (
            _("doctor.recommend.first_connection"),
            [_("doctor.cmd.connect", account=account)],
        )
        if way == "existing_key":
            # Connecting works: it installs the key first. A warning, so
            # that the user knows what the first connection does
            self.add_check(
                "ssh_login",
                WARNING,
                _("doctor.ssh_login.via_existing_key"),
                advice=[connect_once],
            )
        elif way == "password":
            # ...and what it asks for
            self.add_check(
                "ssh_login",
                WARNING,
                _("doctor.ssh_login.via_password", user=config.server_user),
                advice=[connect_once],
            )
        else:
            # Connecting cannot work as things are: an error, with the two
            # ways out. The public key to install by hand need not exist
            # yet: a first connection attempt writes it before it fails
            public_key = manager.public_key_path
            if public_key.exists():
                by_hand: Advice = (
                    _(
                        "doctor.recommend.install_key_by_hand",
                        public_key=public_key,
                        user=config.server_user,
                    ),
                    [],
                )
            else:
                by_hand = (
                    _(
                        "doctor.recommend.install_key_by_hand_later",
                        public_key=public_key,
                        user=config.server_user,
                    ),
                    [_("doctor.cmd.connect", account=account)],
                )
            self.add_check(
                "ssh_login",
                ERROR,
                _("doctor.ssh_login.no_way", methods=", ".join(methods)),
                advice=[
                    (
                        _("doctor.recommend.use_accepted_key"),
                        [_("doctor.cmd.set_key_path", account=account)],
                    ),
                    by_hand,
                ],
            )
        return False

    def _first_connection(
        self, manager: SSHManager, tunnel_info: TunnelInfo
    ) -> Tuple[str, List[str]]:
        """Find out how a first connection would get the account's key
        installed: the two ways the connect flow tries, in its order.

        Two more connections to the server at most, and like the test
        before them they change nothing there or here.

        Returns:
            ("existing_key", []) if a key the user already has logs in;
            otherwise ("password", methods) or ("impossible", methods),
            going by the ways of logging in that the server offers
        """
        hostname, port = tunnel_info.hostname, tunnel_info.port
        self._progress(_("doctor.progress.first_connection"))
        if manager.existing_keys_accepted(hostname, port, record_host_key=False):
            return "existing_key", []
        methods = manager.login_methods(hostname, port, record_host_key=False)
        if offers_password_login(methods):
            return "password", methods
        return "impossible", methods

    @_check("ssh_key")
    def check_ssh_key(self) -> bool:
        """Check the account's SSH key: the private key, then its public half"""
        try:
            config = self.config_manager.get_config()
            ssh_key_path = Path(config.ssh_key_path).expanduser()

            if not ssh_key_path.exists():
                # Nothing to find fault with: the first connection makes
                # the pair
                self.add_check("ssh_key", OK, _("doctor.ssh.key_will_create"))
                self.add_check("ssh_public_key", OK, _("doctor.ssh.pubkey_will_create"))
                return True

            # Connecting fails outright with a key that cannot be loaded
            # (passphrase-protected, unsupported type, unreadable) or
            # that ssh refuses because others can read the file. Both
            # are judged by the connect flow's own checks, in its words
            try:
                load_private_key(ssh_key_path)
                require_key_file_ssh_accepts(ssh_key_path)
            except KeyFileTooOpenError as e:
                self.add_check(
                    "ssh_key",
                    ERROR,
                    str(e),
                    advice=[(_("doctor.recommend.restrict_key"), [e.command])],
                )
                return False
            except SSHError as e:
                self.add_check("ssh_key", ERROR, str(e))
                return False

            self.add_check("ssh_key", OK, _("doctor.ssh.key_exists"))

            # Check public key
            pub_key_path = ssh_key_path.with_suffix(ssh_key_path.suffix + ".pub")
            if pub_key_path.exists():
                self.add_check("ssh_public_key", OK, _("doctor.ssh.pubkey_exists"))
            else:
                self.add_check(
                    "ssh_public_key", WARNING, _("doctor.ssh.pubkey_missing")
                )
            return True

        except (ConfigError, OSError) as e:
            self.add_check("ssh_key", ERROR, str(e))
            return False

    @_check("ssh_config")
    def check_ssh_config(self) -> bool:
        """Check SSH config"""
        ssh_config_path = Path.home() / ".ssh" / "config"
        try:
            if ssh_config_path.exists():
                config = self.config_manager.get_config()
                # The user's file need not be UTF-8, nor in this machine's
                # own encoding: read it the way the connect flow does
                with open(
                    ssh_config_path, "r", encoding="utf-8", errors="surrogateescape"
                ) as f:
                    content = f.read()
                if config.ssh_host_alias in content:
                    self.add_check("ssh_config", OK, _("doctor.ssh.config_exists"))
                else:
                    self.add_check("ssh_config", OK, _("doctor.ssh.config_will_update"))
            else:
                self.add_check("ssh_config", OK, _("doctor.ssh.config_will_create"))

            return True

        except OSError as e:
            # The connect flow stops at a config file it cannot read or
            # write: an error here as well, in its words
            self.add_check(
                "ssh_config",
                ERROR,
                _(
                    "error.ssh_config_unusable",
                    path=ssh_config_path,
                    error=e.strerror or e,
                ),
            )
            return False
        except ConfigError as e:
            self.add_check("ssh_config", ERROR, str(e))
            return False

    @_check("host_key")
    def check_host_key(self) -> bool:
        """Report what is on record for the server.

        For information, with one exception: a host key file that cannot
        be read stops every connection, and is an error here as well, in
        the connect flow's words. The file being there says little: what
        counts is a record for this account's alias in it.

        Returns:
            False if the host key file is unusable
        """
        try:
            config = self.config_manager.get_config()
            recorded = AliasHostKeyPolicy(
                config.ssh_host_alias, self.config_manager.known_hosts_file
            ).recorded_keys()
        except (ConfigError, SSHError) as e:
            self.add_check("host_key", ERROR, str(e))
            return False
        if recorded:
            self.add_check("host_key", OK, _("doctor.hostkey.recorded"))
        else:
            self.add_check("host_key", OK, _("doctor.hostkey.none"))
        return True

    @_check("ssh_command")
    def check_ssh_command(self) -> bool:
        """Check that there is an `ssh` to run.

        The connect flow ends by running it, and `ssh <alias>` is what the
        Host block is for: without it nothing works, an error.
        """
        if shutil.which("ssh"):
            self.add_check("ssh_command", OK, _("doctor.command.found", command="ssh"))
            return True
        self.add_check(
            "ssh_command",
            ERROR,
            _("doctor.command.not_found", command="ssh"),
            advice=[self._advice_ssh_client()],
        )
        return False

    def display_results(self):
        """Display diagnosis results"""
        # Create results table
        table = Table(
            title=_("doctor.title"), show_header=True, header_style="bold magenta"
        )
        # The first two columns take what their content needs, the details
        # get the rest of the line. What does not fit there goes on to the
        # next line and is never cut short: the default ("ellipsis") drops
        # the end of a path, a tunnel address or a command, and the last
        # character of any line of Chinese that fills the column exactly
        table.add_column(_("doctor.column.check"), style="cyan", no_wrap=True)
        table.add_column(_("doctor.column.status"), justify="center", no_wrap=True)
        table.add_column(_("doctor.column.message"), style="white", overflow="fold")

        labels = {
            OK: "[green]OK[/green]",
            WARNING: "[yellow]WARN[/yellow]",
            ERROR: "[red]FAIL[/red]",
            SKIPPED: "[dim]SKIP[/dim]",
        }
        for result in self.checks:
            # Messages embed error text and tunnel names: not Rich markup
            table.add_row(
                escape(result.name), labels[result.status], escape(result.message)
            )

        console.print("\n")
        console.print(table)

        # Show summary
        console.print("\n")
        if self.has_error:
            console.print(
                Panel.fit(
                    _("doctor.summary.has_errors"),
                    style="red",
                    title=_("doctor.summary.title"),
                )
            )
        elif self.has_warning:
            console.print(
                Panel.fit(
                    _("doctor.summary.has_warnings"),
                    style="yellow",
                    title=_("doctor.summary.title"),
                )
            )
        else:
            # "Ready to connect" only after the connection itself was tried
            if self.ssh_tested:
                all_good = _("doctor.summary.all_good")
            else:
                all_good = _("doctor.summary.all_good_untested")
            console.print(
                Panel.fit(all_good, style="green", title=_("doctor.summary.title"))
            )

        # What to do about the failed checks. Each line is printed as it is
        # and left to the terminal to wrap: a command that the terminal
        # wraps is still one line when it is selected and copied
        recommendations = self._recommendations()
        if recommendations:
            console.print(f"\n[bold]{_('doctor.recommendations')}:[/bold]\n")
            for line in recommendations:
                console.print(line, soft_wrap=True)

    def _recommendations(self) -> List[str]:
        """Rich-markup lines saying what to do about the failed checks."""
        lines: List[str] = []
        for text, commands in self.advice:
            # Advice can name a tunnel or a path: data, not Rich markup
            lines.append(f"  [cyan]•[/cyan] {escape(text)}")
            lines.extend(f"    [dim]{escape(command)}[/dim]" for command in commands)
        return lines

    def run(self) -> bool:
        """Run all diagnostics and show what they found.

        Returns:
            False if connecting cannot work as things are
        """
        console.print(f"[bold cyan]{_('doctor.running')}[/bold cyan]\n")

        # A spinner while the checks run, with what is being waited for
        with console.status("") as status:
            self._status = status
            try:
                self.diagnose()
            finally:
                self._status = None

        # Display results
        self.display_results()

        return not self.has_error

    def diagnose(self) -> None:
        """Make the checks and show nothing: what they found is in `checks`
        (and, for `doctor -f json`, in `to_dict`)."""
        # Without a configuration that can be read there is nothing else to
        # look at. That one finding is all there is to show: a dozen rows
        # that say "not checked" would only bury it
        if not self.check_config():
            return

        has_password = self.check_password()
        self.check_network()
        key_usable = self.check_ssh_key()
        self.check_ssh_config()
        host_keys_usable = self.check_host_key()
        self.check_ssh_command()

        # Cpolar can only be asked with a password
        if has_password:
            self.check_cpolar_auth()
        self.check_shared_login()

        # The connection itself, if there is a tunnel to try it on. A key
        # or a host key file that is reported as unusable would only fail
        # once more, with the same words
        if not self.try_ssh:
            self.skip("ssh_server", _("doctor.skip.no_ssh_option"))
            self.skip("ssh_login", _("doctor.skip.no_ssh_option"))
        elif self.tunnel is None:
            pass  # no tunnel, or its name does not resolve: said below
        elif not key_usable:
            self.skip("ssh_server", _("doctor.skip.no_key"))
        elif not host_keys_usable:
            self.skip("ssh_server", _("doctor.skip.no_host_keys"))
        else:
            self.check_ssh_server(self.tunnel)

        self._skip_what_was_not_checked()

    def _skip_what_was_not_checked(self) -> None:
        """Give every check that was not made its row, with what it lacked.

        The results have the same rows in the same order on every run. A
        check that is simply missing from them leaves the reader to guess
        whether it passed.
        """
        status = {result.id: result.status for result in self._results}
        lacked = {
            "ssh_public_key": _("doctor.skip.no_key"),
            "cpolar_auth": _("doctor.skip.no_password"),
            "tunnel": _("doctor.skip.no_login"),
            "tunnel_dns": _("doctor.skip.no_tunnel"),
            "ssh_server": (
                _("doctor.skip.no_dns")
                if status.get("tunnel") == OK
                else _("doctor.skip.no_tunnel")
            ),
            "ssh_login": _("doctor.skip.no_server"),
        }
        for check_id, reason in lacked.items():
            if check_id not in status:
                self.skip(check_id, reason)
