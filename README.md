# Cpolar Connect

<div align="center">

[![PyPI version](https://img.shields.io/pypi/v/cpolar-connect.svg)](https://pypi.org/project/cpolar-connect/)
[![Python](https://img.shields.io/pypi/pyversions/cpolar-connect.svg)](https://pypi.org/project/cpolar-connect/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

中文 | [English](./README_en.md)

**🚀 自动化管理 cpolar 内网穿透连接的命令行工具**

</div>

## ✨ 为什么需要这个工具？

cpolar 免费版的隧道地址会时不时重置，每次都需要：
1. 登录 cpolar 网站查看新地址
2. 手动更新 SSH 配置
3. 记住新的端口号

**Cpolar Connect 会解决这些问题。**

## 🎯 主要特性

- 🔄 **自动更新**: 自动获取最新的 cpolar 隧道地址
- ⚡ **一键连接**: 无需记忆地址和端口
- 🔑 **SSH 密钥**: 自动配置免密登录
- 🛡️ **主机密钥校验**: 自动记录并校验服务器主机密钥，防中间人攻击
- 👥 **多账户**: `cpc use` / `-a` 在多个 cpolar 账户间快捷切换
- 📦 **简单安装**: 一行命令即可使用

## 📦 安装方法

### 方式一：使用 uv（推荐，最快）

首先安装 uv：

**Linux/macOS:**
```bash
# 使用官方安装脚本
curl -LsSf https://astral.sh/uv/install.sh | sh

# 或使用 pip
pip install uv
```

**Windows:**
```powershell
# 使用 PowerShell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"

# 或使用 pip
pip install uv
```

然后运行 cpolar-connect：
```bash
# 直接运行（无需安装）
uvx cpolar-connect

# 或安装到系统
uv tool install cpolar-connect
```

### 方式二：使用 pipx（独立环境）

```bash
# 安装
pipx install cpolar-connect

# 升级
pipx upgrade cpolar-connect
```

### 方式三：使用 pip

```bash
pip install cpolar-connect
```

## 🚀 快速开始

### 服务器端配置

> 服务器需要先安装并运行 cpolar，详见 [服务器配置指南](docs/SERVER_SETUP.md)

快速配置（Linux）：
```bash
# 1. 安装 cpolar
curl -L https://www.cpolar.com/static/downloads/install-release-cpolar.sh | sudo bash

# 2. 配置认证（需要先注册 cpolar 账号）
cpolar authtoken YOUR_TOKEN

# 3. 设置开机自启
sudo systemctl enable cpolar
sudo systemctl start cpolar

# 4. 查看用户名（客户端配置需要）
whoami
```

### 客户端配置

#### 1️⃣ 初始化配置

```bash
cpolar-connect init
```

交互式配置向导（三步完成）：

```
┌ Cpolar Connect 配置向导
◆  步骤 1: Cpolar 账户
│  请输入 cpolar 用户名: your@email.com
│  ✓ 用户名: your@email.com
│  请输入 cpolar 密码: ********
│  ✓ 密码已保存
│  ◌ 正在验证账户...
│  ✓ 账户验证成功
◆  步骤 2: 服务器配置
│  请输入服务器用户名: root
│  ✓ 服务器用户: root
│  请输入要转发的端口（逗号分隔） (8888,6666): 8888
│  ✓ 端口: 8888
◆  步骤 3: 连接选项
│  更新后自动连接？ (Y/n):
│  ✓ 自动连接: 是
│
│  ─── 配置摘要 ───
│  用户名:     your@email.com
│  密码:       是
│  服务器用户: root
│  端口:       8888
│  自动连接:   是
│
└ 配置完成！开始连接：cpolar-connect
```

#### 2️⃣ 连接服务器

```bash
# 直接连接
cpolar-connect

# 或使用环境变量提供密码
CPOLAR_PASSWORD=your_password cpolar-connect
```

**就这么简单！** 工具会自动：
- 登录 cpolar 获取最新地址
- 生成 SSH 密钥（首次）
- 配置免密登录
- 建立连接并转发端口

## ⚙️ 配置管理

### 查看配置
```bash
cpolar-connect config show
```

### 修改配置
```bash
# 修改服务器用户
cpolar-connect config set server.user root

# 修改端口
cpolar-connect config set server.ports 8080,3000

# 同一个 cpolar 账号下有多台机器时，指定使用哪条隧道（名称见 cpolar 控制台）
cpolar-connect config set tunnel.name ssh
# 恢复为自动选择第一条 SSH 隧道
cpolar-connect config unset tunnel.name

# 直接使用一把服务器已经认可的密钥，跳过公钥上传（以 ~/.ssh/id_ed25519 为例）。
# 该文件必须已经存在，且是无口令的 RSA/Ed25519/ECDSA 私钥；路径不对时会有提示
cpolar-connect config set ssh.key_path ~/.ssh/id_ed25519

# 直接编辑配置文件
cpolar-connect config edit
```

### 切换语言
```bash
# 中文
cpolar-connect language zh

# English
cpolar-connect language en
```

### 查看状态
```bash
cpolar-connect status
```

显示当前隧道地址、SSH 配置等信息（不发起连接）：

| 字段 | 值 |
|------|-----|
| 隧道 | tcp://x.tcp.vip.cpolar.cn:xxxxx |
| 主机 | x.tcp.vip.cpolar.cn |
| 端口 | xxxxx |
| SSH 别名 | cpolar-server |
| SSH 密钥 | ~/.ssh/id_rsa_cpolar |
| 自动连接 | 是 |
| 转发端口 | 8888 |

`cpolar-connect -f json status` 输出 JSON，供脚本使用。取不到隧道时 `status` 为 `offline`，原因写在 `error` 字段里，冒号前面的词是固定的：

| `error` 的开头 | 含义 |
|------|------|
| `auth_missing` | 没有密码 |
| `password_unreadable` | 密码文件读不出来 |
| `auth_failed` | 登录被拒绝 |
| `tunnel_not_found` | 没有隧道在线，或 `tunnel.name` 指定的那条不在线 |
| `tunnel_failed` | 控制台读取出错（例如会话过期） |
| `network_failed` | 网络错误 |

## 🔒 密码管理

### 选项 1：初始化时保存（推荐）
运行 `cpolar-connect init` 时输入密码，会自动存储到 `~/.cpolar_connect/accounts/<账户>/.password` 文件。

### 选项 2：环境变量
```bash
export CPOLAR_PASSWORD=your_password
cpolar-connect
```

### 选项 3：临时通过环境变量提供
初始化时密码直接按回车跳过，连接前通过 `CPOLAR_PASSWORD` 环境变量提供。

### 补存或更换密码
```bash
cpolar-connect config set-password
```

只询问密码（输入不回显），先向 cpolar 校验再保存：校验不通过不会保存，原来保存的密码不受影响。初始化时跳过了密码、在 cpolar 网站上改过密码、或密码文件损坏时使用，不必重新运行 `init`。

## 🛡️ 主机密钥校验

从 v0.2.4 起，工具会校验服务器的 SSH 主机密钥以防中间人攻击：

- 首次连接自动记录服务器主机密钥到 `~/.cpolar_connect/accounts/<账户>/known_hosts`（TOFU，按 SSH 别名存储，不受隧道地址变化影响）
- 之后每次连接（包括密钥测试与公钥上传）都会校验，密钥不一致将拒绝连接
- 服务器重装，或让某个账户改连另一台机器（例如修改了 `tunnel.name`）导致主机密钥合法变更时，运行以下命令重置后重连（非当前账户请加 `-a <账户>`）：

```bash
cpolar-connect config clear-hostkey
```

此外，首次连接会先尝试使用已有 SSH 密钥（ssh-agent/默认密钥）自动完成公钥上传，成功则全程无需输入服务器密码。

## 👥 多账户

从 v0.3.0 起支持多个 cpolar 账户（对应不同服务器）。所有命令均可使用短入口 `cpc`（与 `cpolar-connect` 完全等价）：

```bash
cpc init -a work          # 创建账户 work 并切换过去（SSH 别名自动为 cpolar-work）
cpc use home              # 切换当前账户，长期生效
cpc -a work               # 临时用 work 账户连接一次，不改当前选择
cpc list                  # 列出所有账户（等价于 cpc account list）
cpc account remove work   # 删除账户（连带清理对应的 SSH 配置块）
```

- 账户解析优先级：`-a` 参数 > `CPOLAR_ACCOUNT` 环境变量 > 当前账户 > `default`
- 旧版单账户配置会在升级后首次运行时自动迁移为 `default` 账户，无需任何操作
- 注意：`CPOLAR_PASSWORD` 环境变量对所有账户生效，各账户密码不同时请勿使用
- 多台机器共用同一个 cpolar 账号时，请为每个账户设置 `tunnel.name`（如 `cpc -a work config set tunnel.name ssh`），否则都会连到第一条 SSH 隧道（检测到多条时会提示，`cpolar-connect doctor` 也会指出没有设置的账户）。隧道名相同的两台机器无法用 `tunnel.name` 区分，需要在其中一台的 cpolar 配置里给隧道改名
- 已知限制：PyPI 上存在同名的 `cpc` 包（竞赛编程工具）。若你已安装该包，用 pipx/uv tool 安装本工具时会因命令名冲突需要 `--force`；主入口 `cpolar-connect` 不受影响

## 📚 使用场景

### Jupyter Notebook
```bash
# 配置端口 8888
cpolar-connect config set server.ports 8888

# 连接后本地访问
# http://localhost:8888
```

### 多端口转发
```bash
# 配置多个端口
cpolar-connect config set server.ports 8888,6006,3000

# 连接后：
# localhost:8888 -> 服务器:8888 (Jupyter)
# localhost:6006 -> 服务器:6006 (TensorBoard)
# localhost:3000 -> 服务器:3000 (Web App)
```

### SSH 别名快速连接
```bash
# 连接成功后，可使用别名
ssh cpolar-server
```

## 🔔 适用范围与限制

- 支持的套餐：当前仅支持并在 cpolar 免费套餐（Free）下验证。该工具依赖"隧道地址会周期性重置"的前提来获取最新地址并更新 SSH 配置。
- 订阅套餐：订阅套餐（如固定域名、自定义域名、专属隧道、多隧道等）未在本工具中做兼容性验证，行为未预期

## 📁 文件位置

- 配置文件：`~/.cpolar_connect/accounts/<账户>/config.json`
- 密码文件：`~/.cpolar_connect/accounts/<账户>/.password`（权限 600）
- 主机密钥：`~/.cpolar_connect/accounts/<账户>/known_hosts`
- 当前账户：`~/.cpolar_connect/current`
- SSH 密钥：`~/.ssh/id_rsa_cpolar`
- 日志文件：`~/.cpolar_connect/logs/cpolar.log`

## 🏥 诊断工具

遇到问题时，使用内置诊断工具快速定位：

```bash
cpolar-connect doctor
```

| 检查项 | `id` | 说明 |
|--------|------|------|
| 配置文件 | `config` | 配置文件能否读取、是否完整 |
| 密码存储 | `password` | 有没有 cpolar 密码 |
| 网络连接 | `network` | 能否访问该账户登录的 cpolar 控制台（`cpolar.base_url`） |
| SSH 私钥 | `ssh_key` | 私钥能否使用（还没有时，首次连接会生成） |
| SSH 公钥 | `ssh_public_key` | 公钥文件是否存在 |
| SSH 配置 | `ssh_config` | `~/.ssh/config` 能否读取 |
| 服务器主机密钥 | `host_key` | 是否已记录服务器的主机密钥 |
| SSH 命令 | `ssh_command` | 本机有没有 `ssh` 命令 |
| Cpolar 认证 | `cpolar_auth` | 能否登录 cpolar |
| 隧道状态 | `tunnel` | 有没有在线的隧道（设置了 `tunnel.name` 时指那一条） |
| 隧道域名解析 | `tunnel_dns` | 隧道域名在当前网络能否解析 |
| SSH 服务器 | `ssh_server` | 隧道另一端的 SSH 服务能否连上，主机密钥是否与记录一致 |
| 密钥登录 | `ssh_login` | 服务器是否接受本机的密钥；还不接受时，首次连接能不能把公钥装上去 |

这 13 行每次都在、顺序不变。另有“隧道选择”（`tunnel_selection`）一行只在有话要说时出现：同一个 cpolar 账号下有多条隧道、隧道同名、或多个账户共用一个登录而没有设置 `tunnel.name`。

- `OK`：正常。`WARN`：不影响连接，但值得知道。`FAIL`：照现在这样连接不上（命令的退出码为 1）。`SKIP`：这一项没有检查，详情里写明缺什么（例如“需要 cpolar 密码”）；它本身不算问题，不影响退出码。
- 处理办法列在表格下方，每条命令独占一行，可以整行复制。
- 最后两项会实际连接服务器的 SSH 并尝试登录，但两边都不做任何改动：尚未记录的主机密钥不会被记录，也不会安装公钥。服务器还不接受本机的密钥时，会再连最多两次，查清首次连接靠什么安装公钥：本机另一把服务器已接受的密钥、服务器密码，还是两条路都不通（这时是 `FAIL`，并给出办法）。
- `cpolar-connect doctor --no-ssh` 跳过这两项，不向服务器发起任何 SSH 连接。
- 某一项显示“这项检查未能完成（程序内部错误）”时，问题出在程序自身而不是你的环境，详情在表格下方给出的日志文件里。

`cpolar-connect -f json doctor` 输出 JSON，供脚本使用，退出码与表格输出相同：

```json
{
  "account": "default",
  "result": "warnings",
  "ssh_tested": true,
  "checks": [
    {"id": "config", "status": "ok", "name": "配置文件", "message": "配置有效"}
  ],
  "advice": [
    {"text": "连接一次即可：首次连接会安装公钥", "commands": ["cpolar-connect -a default"]}
  ]
}
```

脚本按 `result`（`ok` / `warnings` / `errors`）以及各项检查的 `id` 和 `status`（`ok` / `warning` / `error` / `skipped`）判断，这些取值不随界面语言变化；`name`、`message`、`advice` 是给人看的。`ssh_tested` 表示这次是否连上了服务器的 SSH。输出是纯 ASCII，中文以 `\uXXXX` 转义，任何 JSON 解析器都能还原。

## ❓ 常见问题

### 无法连接？
1. 运行诊断：`cpolar-connect doctor`
2. 确认服务器 cpolar 正在运行：`sudo systemctl status cpolar`
3. 确认用户名密码正确
4. 查看详细日志：`CPOLAR_LOG_LEVEL=DEBUG cpolar-connect`

### 提示无法解析隧道域名？
有些网络（例如部分校园网、公司网络）的 DNS 不解析隧道域名。这时连接会失败并提示“本机无法解析隧道域名”，`cpolar-connect doctor` 的“隧道域名解析”一项也会显示失败。这与服务器无关，可以：
- 换一个网络（例如手机热点）或 DNS 服务器后重试；
- 或者用其他方式查到该域名的 IP，写入 hosts 文件后重试。

即使这次没有连上，`~/.ssh/config` 里的地址也会更新为隧道的当前地址（同一个 cpolar 账号下有多条 SSH 隧道而没有指定 `tunnel.name` 时除外）。写脚本时可以用 `cpolar-connect -f json status` 取得当前域名，即输出中的 `tunnel.hostname`。

### 如何卸载？
```bash
# uv
uv tool uninstall cpolar-connect

# pipx
pipx uninstall cpolar-connect

# pip
pip uninstall cpolar-connect
```

### 支持哪些系统？
- ✅ Linux (Ubuntu, CentOS, Debian...)
- ✅ macOS
- ✅ Windows（本机和服务器都可以；作为服务器时需要启用系统自带的 OpenSSH Server，见[服务器配置指南](docs/SERVER_SETUP.md)）

## 🤝 贡献

欢迎提交 Issue 和 Pull Request！

## 📄 许可证

MIT License - 详见 [LICENSE](LICENSE)

## 🔗 相关链接

- [cpolar 官网](https://www.cpolar.com)
- [服务器配置指南](docs/SERVER_SETUP.md)
- [问题反馈](https://github.com/Hoper-J/cpolar-connect/issues)

---

<div align="center">
    <strong>感谢你的STAR🌟，希望这一切对你有所帮助。</strong>


</div>
