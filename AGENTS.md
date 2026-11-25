# AGENTS.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **Audience**: LLM-driven engineering agents and human developers working on the cpolar-connect project

## Project Overview

cpolar-connect is a Python CLI tool (Python ≥3.8) that automates cpolar tunnel management and SSH connections. It solves the problem of dynamic host/port changes in cpolar's free version by automatically updating configurations and establishing SSH connections to remote servers through cpolar tunnels.

## Required Development Workflow

Before committing changes, run these commands in sequence:

```bash
# Sync dependencies (including dev)
uv sync --extra dev

# Format and lint
uv run black src/ tests/ --line-length=88
uv run isort src/ tests/ --profile=black

# Run tests
uv run pytest tests/ -v
```

## Repository Structure

| Path | Purpose |
|------|---------|
| `src/cpolar_connect/` | Main library source code |
| `├─ cli.py` | CLI entry point, command parsing, output rendering |
| `├─ config.py` | Configuration management with Pydantic |
| `├─ auth.py` | Cpolar authentication logic |
| `├─ tunnel.py` | Tunnel discovery and management |
| `├─ ssh.py` | SSH operations and config updates |
| `├─ doctor.py` | Diagnostic tool for troubleshooting |
| `├─ i18n.py` | Internationalization (Chinese/English) |
| `├─ prompts.py` | Clack-style step prompts for CLI |
| `└─ exceptions.py` | Custom exception classes |
| `tests/` | Test suite |
| `├─ conftest.py` | Shared fixtures: real HTML samples, autouse isolation of home/env/language, a private key writer, a loopback SSH server (password logins, the public keys it is told to accept, the logins it is told to offer; it counts its connections), a reader of what a table shows in its last column |
| `├─ test_auth.py` | Authentication tests |
| `├─ test_tunnel.py` | Tunnel parsing & selection tests |
| `├─ test_config_basic.py` | Configuration tests |
| `├─ test_accounts.py` | Account name validation & per-account paths |
| `├─ test_migration.py` | Legacy layout migration tests |
| `├─ test_cli_accounts.py` | Multi-account CLI surface tests |
| `├─ test_hostkey.py` | Host key TOFU, alias/user safety & ssh_config rendering tests |
| `├─ test_ssh_upload.py` | Key pre-check, upload & passwordless bootstrap tests; what a first connection can use (keys the user already has, the logins the server offers) |
| `├─ test_connect_flow.py` | Connect flow tests: bootstrap, hints after errors, what a failed run leaves in ~/.ssh/config; `status` and the causes it names; what the installed command (`main`) does with an error nothing expects |
| `├─ test_doctor.py` | Doctor tests: the checks one by one, whole runs against the loopback server, the rows of the table, `--no-ssh`, `-f json`, faults of the program |
| `├─ test_prompts.py` | Prompt cancellation semantics |
| `├─ test_i18n_keys.py` | i18n guards: keys, placeholders, commands that name the account and end their line |
| `├─ test_verify_credentials.py` | Credential verification at `init`, and `config set-password` |
| `├─ test_status_local_only.py` | Status command tests |
| `└─ e2e/test_real_sshd.py` | Connect flow against a real sshd (opt-in via `CPOLAR_E2E_*`, run by CI) |
| `.github/workflows/ci.yml` | CI: format check, tests on Linux/macOS/Windows (Python 3.8 & 3.13), end-to-end tests against Linux and Windows sshd; installs the versions pinned in `uv.lock` |
| `.github/workflows/newest-deps.yml` | The unit tests against the newest dependency versions the requirements allow (what a fresh install gets), on Linux and Windows, on every push and weekly |
| `docs/` | Documentation directory |

## Development Commands

### Environment Setup
```bash
git clone https://github.com/Hoper-J/cpolar-connect
cd cpolar-connect
uv sync --extra dev  # Install with dev dependencies
```

### Running the Application
```bash
cpolar-connect              # Default: connect to server (short alias: cpc)
cpolar-connect init         # Initialize configuration (init -a <name> creates an account)
cpolar-connect use <name>   # Switch current account
cpolar-connect list         # List accounts (alias of `account list`)
cpolar-connect config show  # Display configuration
cpolar-connect config set-password  # Store the cpolar password (checked with cpolar first)
cpolar-connect status       # Show tunnel status
cpolar-connect doctor       # Diagnose issues (--no-ssh: without connecting to the server)
cpolar-connect -f json status|doctor  # The same for scripts
cpolar-connect -a <name> …  # Run any command against a specific account
```

### Code Quality Tools
```bash
# Format code with Black
uv run black src/ tests/ --line-length=88

# Sort imports with isort
uv run isort src/ tests/ --profile=black

# Run tests
uv run pytest tests/ -v
```

## Architecture Overview

### Module Structure
The project follows a modular architecture under `src/cpolar_connect/`:

- **cli.py**: Entry point for the CLI application. Handles command parsing, orchestrates the connection workflow, and renders all user-facing output (i18n-aware). The commands deal with the errors they expect; an exception that none of them expects is a fault of the program and ends in `main()`: one line with the kind of error, its message and the log file (`_report_internal_error`; a JSON object where `-f json` was asked for), the traceback going to the log at CRITICAL so that no configured log level drops it. Tests call `cli` and go around `main()`, so that such an exception fails the test with its traceback
- **config.py**: Configuration management using Pydantic models. Owns account resolution/validation, per-account paths, legacy-layout migration, and password file storage. `get_password` returns None only when there is no password: a password file that is there and cannot be read raises `PasswordFileError`, and `set_password` replaces a file it cannot open, because storing the password again is what the user is told to do about it. Returns data for CLI to render
- **auth.py**: Cpolar authentication logic. Manages login sessions and credentials
- **tunnel.py**: Tunnel information retrieval and management. Parses cpolar dashboard to get current tunnel details
- **ssh.py**: SSH key generation, config updates, and connection management. Handles ~/.ssh/config modifications and host key verification (`AliasHostKeyPolicy`: TOFU keyed by SSH alias). Returns status for CLI to render
- **doctor.py**: Diagnostic tool that checks configuration, whether the dashboard answers that the account logs in to (`cpolar.base_url`, the address login and tunnel lookup use, and the one the `curl` and `ping` of the advice are given for), authentication, SSH setup, tunnel status, whether the tunnel's host name resolves on this network (it does not on some campus networks, and then everything before it is in order while connecting fails), and last the SSH connection itself (`check_ssh_server`): whether a server answers behind the tunnel, whether its host key is the one on record, whether it accepts the key. That is the connect flow's own test (`SSHManager.test_ssh_connection`) with `record_host_key=False`: a diagnosis changes nothing, so a host key that is not on record yet stays unrecorded, while one that differs from the record is refused as everywhere. Where the key is not accepted yet, `_first_connection` finds out whether a first connection could install it, by the two ways the connect flow tries and in its order: a key the user already has (`SSHManager.existing_keys_accepted`), then the server password (`SSHManager.login_methods`, see step 5 of the connection workflow). That is two more connections at most, with `record_host_key=False` as well, and the difference between a warning ("connect once") and an error (no way to install the key, with the two ways out). `doctor --no-ssh` (`try_ssh=False`) makes none of these connections. The SSH key is judged by the connect flow's own functions as well (`load_private_key`, `require_key_file_ssh_accepts`), so that a key which stops a connection is an error here too, in the same words, and a key the connect flow accepts (mode 400, say) is not reported. What a check found is a `CheckResult`, read by its fields and never taken apart as a tuple: the check's `id` (one of `CHECKS`; scripts go by it in `doctor -f json`, so it is not translated and does not change, and both READMEs list them), its `status`, the name people read (the message `doctor.check.<id>`) and the message. A check has one row: reporting again replaces its result (`add_check`), except for the findings about the choice of tunnel (`tunnel_selection`), which stand next to each other and appear only when there is something to say. The rows are shown in the order of `CHECKS` whatever order the checks ran in, and they are the same 13 on every run: a check that was not made is reported as `SKIPPED` with what it lacked (`_skip_what_was_not_checked`: the cpolar password, a login, a tunnel, a name that resolves, a usable key or host key file, or `--no-ssh`), because a check that is missing from the table leaves the reader to guess whether it passed. The one exception is a configuration that cannot be read: that finding is shown alone. A status is `ERROR` when connecting cannot work as things are (no password, no tunnel online, the tunnel of `tunnel.name` not online, a key `ssh` refuses, no `ssh` command, a server that does not answer or presents another host key, a key that no first connection can install) and `WARNING` when it can (several tunnels to pick from, other accounts on the same cpolar login while this one has no `tunnel.name`, a server that does not know the key yet but will be given it by the first connection); `SKIPPED` is neither. The summary and the exit status follow from that, and "Ready to connect" is said only after the SSH test (`ssh_tested`). `diagnose()` makes the checks and prints nothing; `run()` adds the spinner and the table, and `to_dict()` is what `doctor -f json` prints (ASCII only, as `status -f json`: it has to pass through any terminal or pipe encoding). A check's message says what was found; what to do about it is the check's `advice`, listed below the table with every command on a line of its own (printed with `soft_wrap`, so that a long one is still one line when it is copied). The commands of an advice are commands and nothing else: a sentence belongs in the text of the advice, and what a command is for is said there too, not in a `# comment` after it (no comment in cmd, nor at an interactive zsh prompt); the same advice is given once, and a command that two findings lead to is listed once, under the first. While `run` is at work a spinner says what is being waited for (`_progress`), on a terminal only. A configuration that cannot be read ends the run after that one finding: every other check would only report it again, and a dozen rows that say "not checked" would bury it. Failures are told apart, not lumped under the nearest check: of the errors of the tunnel lookup only `TunnelNotFoundError` means "no tunnel" and gets the advice for the server, any other `TunnelError` is shown as it is, and a `NetworkError` there belongs to the tunnel check, not to the login that had worked; `check_host_key` reads the record for the alias (a file that is there says nothing) and makes an unusable host key file an error once, after which the SSH test is not run into it again. The cpolar session of a run is closed again (`finally: auth.logout()`), as the connect flow and `status` close theirs. Every check is a method marked with `_check(<key of the name it is reported under>)` and catches only what it expects to be wrong with the user's setup (`ConfigError`, `OSError`, `SSHError`, the errors of login, tunnel lookup and the request to the dashboard). Anything else is a fault of the program, and `_check` is the one place in the module that catches `Exception`: the check is reported as not completed (an error), the traceback goes to the log, the checks that follow run as usual, and the advice names the log file, which the CLI hands over (`Doctor(log_file=...)`). A fault is thus neither passed off as a finding about the user's setup nor allowed to end the diagnosis
- **i18n.py**: Internationalization support for Chinese/English messages. Priority: CPOLAR_LANG env var > current account's config (with default-account and legacy-path fallbacks) > system locale > Chinese
- **prompts.py**: Clack-style step prompts providing clean, step-by-step CLI interaction (intro/outro, steps, spinners, confirmations). A spinner left open by an exception is closed by the next output call, so errors start on their own line
- **exceptions.py**: Custom exception classes for different error scenarios

### Connection Workflow
1. **Account Resolution**: `-a` flag > `CPOLAR_ACCOUNT` env > current file > `default`
2. **Authentication**: Login to cpolar using the resolved account's credentials
3. **Tunnel Discovery**: Fetch current tunnel information (host/port) from cpolar dashboard. The account's `tunnel_name` picks a tunnel by dashboard name (several machines can share one cpolar account); unset, the first tunnel to local port 22 is used and any other SSH tunnels are reported as a warning. Either way a tunnel to local port 22 comes before other TCP tunnels; when there is none, the first TCP tunnel is used and the warning says so. Same-named tunnels cannot be told apart and are warned about too. A `tunnel_name` that is not online while other tunnels are raises `TunnelNameNotFoundError` (wrong name, or that machine is down)
4. **SSH Test**: Key auth with what the generated Host block offers: the configured key (`ssh_key_path`) plus ssh-agent keys (`IdentityFile` without `IdentitiesOnly`), but not the default key files, which an explicit `IdentityFile` makes `ssh` skip. Agent keys are left out when the user's own ssh configuration keeps `ssh` from using them (`IdentitiesOnly yes`, `IdentityAgent none`; asked of `ssh -G` by `_ssh_offers_agent_keys`). The key file must be one `ssh` will use: on POSIX a key of the user's own that group or others can read is refused with the `chmod` to run (`require_key_file_ssh_accepts`). Server host key is TOFU-recorded and verified per alias (`AliasHostKeyPolicy`): once a key is on record, only a key on record is accepted, a key of another type included (it would let anyone on the tunnel's path in), and the server is asked for the recorded key type first, as `ssh` does, so that a server with a key per type still passes. A damaged record in the host key file is an error, never skipped. `doctor` makes the same test with `record_host_key=False`, which records nothing. Only missing/rejected keys lead to bootstrap; an unreachable server, a failed handshake, an unloadable key or an unusable host key file raises `SSHError`. `SSHManager._open_client` tells these apart by phase: after the host key is accepted, a failure is about credentials, unless the connection itself broke (`OSError`), which is reported as that. Before that point no SSH session came about and nothing was learned about the server: that is the subclass `ServerUnreachableError` (the name does not resolve, nothing answers, the handshake fails). A name that does not resolve gets a message of its own, because the cause is the client network's DNS (some networks do not resolve tunnel host names) and advice about sshd would mislead
5. **Bootstrap (first connection only)**: Generate key pair, install public key via existing SSH keys (agent/default), falling back to server password (an empty password is still tried, never skipped). Before the user is asked for that password the server is asked whether it takes one (`SSHManager.require_password_login`): `login_methods` sends the "none" request, which a server answers with the logins it offers, on a connection of its own (one on which keys were refused may be closed by then, and only the first "none" request is free of sshd's failure count). A server that takes none ends the run with `PasswordLoginUnavailableError` and the ways out, without a prompt for a password that could come to nothing; `offers_password_login` is the one place that says which answers count ("password", "keyboard-interactive", and "none": an account without a password, where the empty one works). What is installed is the line of the `.pub` file, which must be the public half of the configured private key (`_public_key_to_install`). The key always lands on a line of its own (a missing final newline in `authorized_keys` is added first), and "already installed" means an entry as sshd reads it (`_authorized_key`: the key at the start of the line or after one options field), never a substring match. The commands are kept to what sh, bash, zsh, dash, csh and tcsh all understand (no `2>/dev/null`, no `echo`); the real-shell tests run them in each. Every remote command goes through `SSHManager._exec`, which gives up after `_REMOTE_COMMAND_TIMEOUT` seconds of silence (a tunnel can die without a word). A server that introduces itself as OpenSSH for Windows gets none of the POSIX commands (cmd and PowerShell reject them) but one PowerShell script, sent as `powershell.exe -EncodedCommand` so that no default shell interprets it (`_WINDOWS_INSTALL_SCRIPT` in `ssh.py`): it picks the file sshd reads for the account (`administrators_authorized_keys` for administrators unless `sshd_config` has that switched off, else the profile's `.ssh\authorized_keys`) and gives the same guarantees. If that fails, `WindowsServerKeyError` makes the CLI say how to install the key by hand
6. **Config Update**: Rewrite the alias's ~/.ssh/config Host block (`StrictHostKeyChecking accept-new` + per-account `UserKnownHostsFile`). This happens once key authentication works, and in one more case: when the SSH test of step 4 ends in `ServerUnreachableError`, the block is written before the run gives up, and a hint says so (`_record_unreached_address` in `cli.py`). The address is the dashboard's and stays right when this machine cannot get there, and ssh, editors and users' own scripts look it up in the Host block (issue #3: a campus DNS that will not resolve the tunnel's name, which the user resolves by other means). Not even then if the tunnel was one of several that qualified equally (`TunnelInfo.other_candidates`): with several machines on one cpolar login it may be another machine's, and the address in the block may still be the right one. No other failure writes the block: a server whose host key was refused must never become what the alias points at, and a first connection that was given up leaves nothing behind. A config file that cannot be read or written is an `SSHError` naming the file (`_reports_config_file_errors`), never a traceback
7. **Connection**: Establish SSH connection with port forwarding if configured

### Configuration Storage (multi-account)
- Accounts root: `~/.cpolar_connect/accounts/<name>/` (one dir per account, mode 700)
- Main config: `~/.cpolar_connect/accounts/<name>/config.json`
- Passwords: `~/.cpolar_connect/accounts/<name>/.password` or environment variable `CPOLAR_PASSWORD` (applies to ALL accounts)
- Host keys: `~/.cpolar_connect/accounts/<name>/known_hosts` (TOFU, keyed by SSH alias)
- Current account: `~/.cpolar_connect/current`; resolution priority `-a` flag > `CPOLAR_ACCOUNT` env > current file > `default`
- Legacy single-account layout migrates automatically into `accounts/default/` on first run
- SSH keys: Default `~/.ssh/id_rsa_cpolar`, generated as RSA (configurable; may point at an existing passphrase-free RSA/Ed25519/ECDSA key, which skips the upload when the server already accepts it; RSA and ECDSA keys may also be in PKCS#8 form, Ed25519 keys may not, because most builds of `ssh` cannot read that)
- Logs: `~/.cpolar_connect/logs/cpolar.log` (shared across accounts)

### Key Dependencies
`pyproject.toml` states lower bounds only, so an installation gets the newest releases, while `uv.lock` pins what CI and `uv run` use. The two drift apart as upstream releases: `newest-deps.yml` runs the tests against the newest versions every week, and `uv lock --upgrade` brings the lock up to date (it upgrades the tools as well; when a new black formats differently, reformat in the same commit, and note that black's version depends on the Python version, the format check being the one of Python 3.13). No upper bounds unless a release is known to break something.

- **paramiko** (≥ 3.2, for `transport_factory`): SSH operations and key management
- **cryptography**: reads PKCS#8 private keys, which paramiko cannot
- **requests/beautifulsoup4**: Web scraping cpolar dashboard
- **click/rich**: CLI interface and terminal formatting
- **pydantic**: Configuration validation and type safety

## Development Standards

### Code Standards
- Python ≥3.8 with type annotations where applicable
- Follow existing patterns and maintain consistency
- Prioritize readable, understandable code over clever optimizations
- Use Pydantic for configuration validation
- Handle errors with specific exception types from `exceptions.py`

### Error Handling Patterns
- Never use bare `except` - be specific with exception types
- Use custom exceptions: `ConfigError` (`PasswordFileError`), `AuthenticationError`, `TunnelError`, `TunnelNotFoundError`, `TunnelNameNotFoundError`, `SSHError`, `ServerUnreachableError`, `HostKeyChangedError`, `KeyFileTooOpenError`, `KeyInstallError` (`WindowsServerKeyError`, `PasswordLoginUnavailableError`), `NetworkError`
- Do not catch `Exception` to make a message of it: that passes a fault of the program off as something about the user's setup. The two places that catch it on purpose say that it is an internal error and log the traceback (`main()` in `cli.py`, `_check` in `doctor.py`). The login (`CpolarAuth.login`, `get_csrf_token`) and the tunnel lookup (`TunnelManager.get_tunnel_info`) wrap what they expect (`requests.RequestException` as `NetworkError`, their own errors) and pass everything else on, so that a fault there is not answered with advice about credentials. `ssh.py` and `config.py` still have older handlers that turn any exception into their own error type
- A stored password that cannot be read is `PasswordFileError`, never "no password": the connect flow, `status` and `doctor` report it in the same words (which file, and the reason the system gives). The command that puts a missing, unreadable or rejected password right is `config set-password` (the password alone, checked with cpolar before it replaces what is stored), not a rerun of `init`; `init` is named where there is no configuration
- `status -f json` names the cause in `error` by a fixed word before the colon (`auth_missing`, `password_unreadable`, `auth_failed`, `tunnel_not_found`, `tunnel_failed`, `network_failed`; `internal_error` comes from `main()`). Scripts go by that word: a new cause gets a word of its own instead of being lumped under one of these, and both READMEs list them
- `HostKeyChangedError` must never be swallowed or downgraded (it signals a possible MITM); `TunnelNotFoundError` triggers the server-command hint; its subclass `TunnelNameNotFoundError` adds the hint to fix `tunnel.name`; `ServerUnreachableError` is the one failure after which the connect flow still writes the Host block (see step 6), so raise it only where the server was never reached
- Hints that contain a command must name the account (`cpolar-connect -a <name> …`) so they work as printed for a non-current account. A hint that follows an error is printed with `Prompts.log_hint`, which quiet mode (`-q`) does not suppress; `log_info` is for progress. Which hint follows which error is decided in one place, `_print_remedy` in `cli.py`. A finding that `doctor` reports as well does not have its command welded into the text: the text says what was found, and the command travels beside it (`KeyFileTooOpenError.command`, `SelectionWarning.hint` and `.command` from `selection_warnings`), so that the connect flow prints it as a hint on a line of its own and `doctor` lists it below its table, where it can be copied whole. Wherever else a message contains a command, the command is the last thing on its line, without quotes and with nothing after it: a word, a full stop or a bracket would be copied along with it. `test_i18n_keys.py` enforces both rules on the message texts (the account is named, the command ends its line), and checks that every `_()` call supplies the placeholders of its message
- Free-form values (tunnel names, paths, error text) are data: `rich.markup.escape()` them before Rich rendering, and render ssh_config values through `_config_token`/`_config_path`. A table column that holds them gets `overflow="fold"`: Rich's default cuts what does not fit in the cell short with "…" (the end of a path, a tunnel address or a command in an 80-column terminal, and with Chinese text the last character of any line that fills the cell exactly)
- Provide clear error messages with context for debugging
- Log errors appropriately using the configured logging level

### Security Considerations
- Password file (`~/.cpolar_connect/accounts/<name>/.password`) uses 600 permissions (owner read/write only)
- Account names are validated (whitelist regex + reserved names) at every entry point (`-a`, `CPOLAR_ACCOUNT`, `current` file); they feed both filesystem paths and SSH aliases
- SSH keys should have appropriate permissions (600). On a Windows client the equivalent is an access list of the user, SYSTEM and administrators with nothing inherited (`_restrict_to_user` in `ssh.py`), applied to the generated key, and on every run to the key and `~/.ssh/config` (`_keep_acceptable_to_windows_ssh`), which also repairs files left by versions up to 0.3.0. Never create `~/.ssh` with mode `0o700` there (`_make_ssh_dir`): Python ≥ 3.12.4 turns that mode into an inheritable "OWNER RIGHTS" entry, and `ssh.exe` then rejects every key and config file in the directory
- Validate all user inputs, especially for SSH operations
- Sanitize configuration values before using in shell commands. Text written on the server goes through `printf '%s\n' '<single-quoted text>'`, never `echo`: the `echo` of zsh, dash and sh expands backslash sequences, and a public key's comment is free text. `~/.ssh/config` is the user's file and need not be UTF-8: it is read and written with `errors="surrogateescape"` so that other bytes pass through unchanged. Every place that opens it names the encoding, `doctor` included: the machine's own default is not UTF-8 everywhere (GBK on a Chinese Windows), and fails on a UTF-8 file with Chinese comments

### Testing Guidelines
- Tests use real HTML samples from cpolar dashboard (stored in `conftest.py`)
- Use `pytest` with fixtures for isolation
- Every test is isolated by the autouse fixture in `conftest.py`: home (`Path.home` and `HOME`) points at `tmp_path`, `CPOLAR_ACCOUNT`/`CPOLAR_PASSWORD`/`SSH_AUTH_SOCK` are unset, the `ssh -G` question about agent keys is answered without asking (it would read the real `~/.ssh/config`), and the i18n singleton is reset and pinned to English — a developer's real env vars/homedir/locale must never leak into tests. Do not undo it; a test that needs another language or account sets it explicitly
- Do NOT monkeypatch `os.name` to simulate Windows (it breaks pathlib's platform dispatch); patch `platform.system` instead
- The suite also runs on Windows in CI. Mark a test that needs POSIX permission bits or a POSIX shell with `@pytest.mark.posix_only` (skipped on Windows); everything else must pass there
- `tests/e2e/` drives the connect flow against a real sshd, with only cpolar login and tunnel discovery replaced. It is skipped unless `CPOLAR_E2E_SSH_KEY` is set (variables are listed in the module docstring) and it writes to the target account's `authorized_keys`: CI points it at throwaway Linux and Windows machines, never point it at a server that matters
- Mock external services (cpolar API, SSH connections). Where the SSH handshake itself is the subject (which host key a server presents, what `doctor` finds out about a server), the `ssh_server` fixture in `conftest.py` starts a real paramiko server on the loopback interface instead
- Test both success and failure paths
- Run tests: `uv run pytest tests/ -v`

## Important Notes

- Supports both Chinese and English through i18n module
- Requires cpolar server setup as documented in README
- Handles automatic SSH key generation and upload on first connection (tries existing SSH keys via agent/default keys before asking for the server password)
- Port forwarding configuration supports multiple ports (comma-separated)