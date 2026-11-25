# Cpolar Connect

<div align="center">

[![PyPI version](https://img.shields.io/pypi/v/cpolar-connect.svg)](https://pypi.org/project/cpolar-connect/)
[![Python](https://img.shields.io/pypi/pyversions/cpolar-connect.svg)](https://pypi.org/project/cpolar-connect/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[中文](./README.md) | English

**🚀 A command-line tool for automating cpolar tunnel management and SSH connections**

</div>

## ✨ Why This Tool?

The free version of cpolar resets tunnel addresses periodically, requiring you to:
1. Log in to the cpolar website to check the new address
2. Manually update SSH configuration
3. Remember the new port number

**Cpolar Connect solves all these problems.**

## 🎯 Key Features

- 🔄 **Auto-update**: Automatically fetch the latest cpolar tunnel address
- ⚡ **One-click Connection**: No need to remember addresses and ports
- 🔑 **SSH Keys**: Automatic configuration for passwordless login
- 🛡️ **Host Key Verification**: Server host keys recorded and verified automatically (MITM protection)
- 👥 **Multiple Accounts**: Switch between cpolar accounts with `cpc use` / `-a`
- 📦 **Simple Installation**: Ready to use with one command

## 📦 Installation

### Method 1: Using uv (Recommended, Fastest)

First install uv:

**Linux/macOS:**
```bash
# Using official installer
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or using pip
pip install uv
```

**Windows:**
```powershell
# Using PowerShell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"

# Or using pip
pip install uv
```

Then run cpolar-connect:
```bash
# Run directly (no installation needed)
uvx cpolar-connect

# Or install to system
uv tool install cpolar-connect
```

### Method 2: Using pipx (Isolated Environment)

```bash
# Install
pipx install cpolar-connect

# Upgrade
pipx upgrade cpolar-connect
```

### Method 3: Using pip

```bash
pip install cpolar-connect
```

## 🚀 Quick Start

### Server Configuration

> Server needs cpolar installed and running. See [Server Setup Guide](docs/SERVER_SETUP_en.md)

Quick setup (Linux):
```bash
# 1. Install cpolar
curl -L https://www.cpolar.com/static/downloads/install-release-cpolar.sh | sudo bash

# 2. Configure authentication (register cpolar account first)
cpolar authtoken YOUR_TOKEN

# 3. Enable auto-start
sudo systemctl enable cpolar
sudo systemctl start cpolar

# 4. Check username (needed for client configuration)
whoami
```

### Client Configuration

#### 1️⃣ Initialize Configuration

```bash
cpolar-connect init
```

Interactive setup wizard (3 steps):

```
┌ Cpolar Connect Setup
◆  Step 1: Cpolar Account
│  Enter cpolar username: your@email.com
│  ✓ Username: your@email.com
│  Enter cpolar password: ********
│  ✓ Password saved
│  ◌ Verifying account...
│  ✓ Account verified
◆  Step 2: Server Configuration
│  Enter server username: root
│  ✓ Server user: root
│  Enter ports to forward (comma-separated) (8888,6666): 8888
│  ✓ Ports: 8888
◆  Step 3: Connection Options
│  Auto-connect after update? (Y/n):
│  ✓ Auto connect: Yes
│
│  ─── Configuration Summary ───
│  Username:    your@email.com
│  Password:    Yes
│  Server user: root
│  Ports:       8888
│  Auto connect: Yes
│
└ Configuration complete! To connect: cpolar-connect
```

#### 2️⃣ Connect to Server

```bash
# Direct connection
cpolar-connect

# Or provide password via environment variable
CPOLAR_PASSWORD=your_password cpolar-connect
```

**That's it!** The tool will automatically:
- Log in to cpolar to get the latest address
- Generate SSH keys (first time)
- Configure passwordless login
- Establish connection and forward ports

## ⚙️ Configuration Management

### View Configuration
```bash
cpolar-connect config show
```

### Modify Configuration
```bash
# Change server user
cpolar-connect config set server.user root

# Change ports
cpolar-connect config set server.ports 8080,3000

# Several machines on one cpolar account: pick the tunnel by name (see the cpolar dashboard)
cpolar-connect config set tunnel.name ssh
# Back to picking the first SSH tunnel automatically
cpolar-connect config unset tunnel.name

# Use a key the server already accepts and skip the key upload (~/.ssh/id_ed25519 as an example).
# The file must already exist and be an RSA/Ed25519/ECDSA key without a passphrase; a wrong path is pointed out
cpolar-connect config set ssh.key_path ~/.ssh/id_ed25519

# Edit config file directly
cpolar-connect config edit
```

### Switch Language
```bash
# Chinese
cpolar-connect language zh

# English
cpolar-connect language en
```

### View Status
```bash
cpolar-connect status
```

Shows current tunnel address, SSH configuration, etc. (without connecting):

| Field | Value |
|-------|-------|
| Tunnel | tcp://x.tcp.vip.cpolar.cn:xxxxx |
| Host | x.tcp.vip.cpolar.cn |
| Port | xxxxx |
| SSH Alias | cpolar-server |
| SSH Key | ~/.ssh/id_rsa_cpolar |
| Auto Connect | Yes |
| Forward Ports | 8888 |

`cpolar-connect -f json status` prints JSON, for scripts. When no tunnel could be found, `status` is `offline` and the `error` field says why; the word before the colon is fixed:

| `error` starts with | Meaning |
|------|------|
| `auth_missing` | No password |
| `password_unreadable` | The password file cannot be read |
| `auth_failed` | The login was rejected |
| `tunnel_not_found` | No tunnel is online, or not the one named by `tunnel.name` |
| `tunnel_failed` | The dashboard could not be read (a session that expired, say) |
| `network_failed` | Network failure |

## 🔒 Password Management

### Option 1: Save During Init (Recommended)
Enter password when running `cpolar-connect init`, it will be stored in `~/.cpolar_connect/accounts/<account>/.password`.

### Option 2: Environment Variable
```bash
export CPOLAR_PASSWORD=your_password
cpolar-connect
```

### Option 3: Provide via Environment Variable
Press Enter to skip password during init, then provide it via the `CPOLAR_PASSWORD` environment variable before connecting.

### Storing or Replacing the Password Later
```bash
cpolar-connect config set-password
```

Asks for the password alone (the input is hidden) and checks it with cpolar before storing it: a password that is rejected is not stored, and the one stored before is left as it is. For a password that was skipped during init, was changed on cpolar's website, or whose file is damaged; `init` need not be run again.

## 🛡️ Host Key Verification

Since v0.2.4, the tool verifies the server's SSH host key to prevent man-in-the-middle attacks:

- On first connection the server host key is recorded in `~/.cpolar_connect/accounts/<account>/known_hosts` (TOFU, keyed by the SSH alias, unaffected by tunnel address changes)
- Every subsequent connection (including key tests and public key uploads) verifies against it; a mismatch refuses the connection
- If the host key legitimately changed (a server reinstall, or an account pointed at a different machine, e.g. by changing `tunnel.name`), reset it and reconnect (add `-a <account>` for a non-current account):

```bash
cpolar-connect config clear-hostkey
```

Additionally, the first connection tries your existing SSH keys (ssh-agent/default keys) to install the public key automatically — if accepted, no server password is needed at all.

## 👥 Multiple Accounts

Since v0.3.0, multiple cpolar accounts (for different servers) are supported. Every command is also available via the short entry `cpc` (identical to `cpolar-connect`):

```bash
cpc init -a work          # Create account "work" and switch to it (SSH alias: cpolar-work)
cpc use home              # Switch the current account (sticky)
cpc -a work               # Connect once using "work" without changing the current account
cpc list                  # List all accounts (same as cpc account list)
cpc account remove work   # Remove an account (also cleans its SSH config block)
```

- Account resolution priority: `-a` flag > `CPOLAR_ACCOUNT` env var > current account > `default`
- Legacy single-account configs migrate automatically into the `default` account on first run — no action needed
- Note: `CPOLAR_PASSWORD` applies to ALL accounts; unset it if accounts use different passwords
- When several machines share one cpolar account, set `tunnel.name` per account (e.g. `cpc -a work config set tunnel.name ssh`); otherwise every account connects to the first SSH tunnel (a warning is shown when there are several, and `cpolar-connect doctor` points out an account without one). Two machines whose tunnels share a name cannot be told apart by `tunnel.name`: rename the tunnel in one machine's cpolar configuration
- Known limitation: PyPI hosts an unrelated `cpc` package (competitive programming tool). If you have it installed, pipx/uv tool installs of this tool need `--force` due to the command name clash; the primary `cpolar-connect` entry is unaffected

## 📚 Use Cases

### Jupyter Notebook
```bash
# Configure port 8888
cpolar-connect config set server.ports 8888

# Access locally after connection
# http://localhost:8888
```

### Multiple Port Forwarding
```bash
# Configure multiple ports
cpolar-connect config set server.ports 8888,6006,3000

# After connection:
# localhost:8888 -> server:8888 (Jupyter)
# localhost:6006 -> server:6006 (TensorBoard)
# localhost:3000 -> server:3000 (Web App)
```

### SSH Alias Quick Connect
```bash
# After successful connection, use alias
ssh cpolar-server
```

## 🔔 Scope & Limitations

- Supported Plan: Currently supports and is validated on the cpolar Free plan. The tool relies on the assumption that tunnel addresses rotate periodically, then fetches the latest address and updates SSH config accordingly.
- Subscription Plans: Subscription tiers (e.g., fixed domain, custom domain, dedicated tunnels, multi-tunnel) are not validated and are out of the intended scope. Behavior may be unexpected and is not guaranteed.

## 📁 File Locations

- Configuration: `~/.cpolar_connect/accounts/<account>/config.json`
- Password File: `~/.cpolar_connect/accounts/<account>/.password` (mode 600)
- Host Keys: `~/.cpolar_connect/accounts/<account>/known_hosts`
- Current Account: `~/.cpolar_connect/current`
- SSH Key: `~/.ssh/id_rsa_cpolar`
- Log File: `~/.cpolar_connect/logs/cpolar.log`

## 🏥 Diagnostic Tool

When encountering issues, use the built-in diagnostic tool for quick troubleshooting:

```bash
cpolar-connect doctor
```

| Check Item | `id` | Description |
|------------|------|-------------|
| Configuration file | `config` | Whether the config file can be read and is complete |
| Password storage | `password` | Whether there is a cpolar password |
| Network connectivity | `network` | Whether the cpolar dashboard the account logs in to (`cpolar.base_url`) can be reached |
| SSH private key | `ssh_key` | Whether the private key can be used (the first connection creates it if there is none yet) |
| SSH public key | `ssh_public_key` | Whether the public key file exists |
| SSH config | `ssh_config` | Whether `~/.ssh/config` can be read |
| Server host key | `host_key` | Whether the server's host key is on record |
| SSH command | `ssh_command` | Whether this machine has an `ssh` command |
| Cpolar authentication | `cpolar_auth` | Whether the login to cpolar works |
| Tunnel status | `tunnel` | Whether a tunnel is online (the one named by `tunnel.name`, if that is set) |
| Tunnel DNS | `tunnel_dns` | Whether the tunnel's host name resolves on this network |
| SSH server | `ssh_server` | Whether the SSH service behind the tunnel answers, and whether its host key is the one on record |
| Key login | `ssh_login` | Whether the server accepts this machine's key; if not yet, whether a first connection can install it |

These 13 rows are there on every run, in this order. A "Tunnel selection" row (`tunnel_selection`) appears only when there is something to say: several tunnels on one cpolar account, tunnels of the same name, or several accounts on one login without `tunnel.name`.

- `OK`: in order. `WARN`: does not stand in the way of a connection, but worth knowing. `FAIL`: connecting cannot work as things are (the command exits with status 1). `SKIP`: the check was not made, and the details say what it lacked ("needs the cpolar password", say); it is no finding and does not affect the exit status.
- What to do is listed below the table, every command on a line of its own, where it can be copied whole.
- The last two checks open an SSH connection to the server and try to log in, and change nothing on either side: a host key that is not on record yet is not recorded, and no key is installed. When the server does not accept this machine's key yet, up to two more connections find out what a first connection would install it with: another key on this machine that the server accepts, the server password, or neither (a `FAIL` then, with the ways out).
- `cpolar-connect doctor --no-ssh` leaves these two checks out and opens no SSH connection to the server.
- A check shown as "could not be completed (an internal error of the program)" is a fault of the program, not of your setup; the details are in the log file named below the table.

`cpolar-connect -f json doctor` prints JSON, for scripts, with the exit status of the table output:

```json
{
  "account": "default",
  "result": "warnings",
  "ssh_tested": true,
  "checks": [
    {"id": "config", "status": "ok", "name": "Configuration file", "message": "Configuration is valid"}
  ],
  "advice": [
    {"text": "Connect once: the first connection installs the key", "commands": ["cpolar-connect -a default"]}
  ]
}
```

Scripts go by `result` (`ok` / `warnings` / `errors`) and by each check's `id` and `status` (`ok` / `warning` / `error` / `skipped`), which do not follow the interface language; `name`, `message` and `advice` are for people. `ssh_tested` says whether the server's SSH was reached in this run. The output is plain ASCII: text in other scripts is escaped as `\uXXXX`, which every JSON parser turns back.

## ❓ FAQ

### Can't connect?
1. Run diagnostics: `cpolar-connect doctor`
2. Check cpolar is running on server: `sudo systemctl status cpolar`
3. Verify username and password are correct
4. View detailed logs: `CPOLAR_LOG_LEVEL=DEBUG cpolar-connect`

### "Cannot resolve the tunnel's host name"?
Some networks (certain campus or corporate networks, for example) do not resolve tunnel host names. Connecting then fails with "Cannot resolve the tunnel's host name", and the "Tunnel DNS" check of `cpolar-connect doctor` fails as well. The server is not the cause. You can:
- retry on another network (a phone hotspot, say) or with another DNS server; or
- look up the name's address by other means, put it in the hosts file, and retry.

Even when the connection fails, the address in `~/.ssh/config` is updated to the tunnel's current one (unless several SSH tunnels share the cpolar account and no `tunnel.name` is set). Scripts can get the current host name from `cpolar-connect -f json status`: it is `tunnel.hostname` in the output.

### How to uninstall?
```bash
# uv
uv tool uninstall cpolar-connect

# pipx
pipx uninstall cpolar-connect

# pip
pip uninstall cpolar-connect
```

### Which systems are supported?
- ✅ Linux (Ubuntu, CentOS, Debian...)
- ✅ macOS
- ✅ Windows (on your own machine and as the server; a Windows server needs the built-in OpenSSH Server, see the [Server Setup Guide](docs/SERVER_SETUP_en.md))

## 🤝 Contributing

Issues and Pull Requests are welcome!

## 📄 License

MIT License - See [LICENSE](LICENSE)

## 🔗 Links

- [cpolar Official Website](https://www.cpolar.com)
- [Server Setup Guide](docs/SERVER_SETUP_en.md)
- [Issue Tracker](https://github.com/Hoper-J/cpolar-connect/issues)

---

<div align="center">
<strong>Thank you for your STAR🌟, hope all of this helps you.</strong>

</div>
