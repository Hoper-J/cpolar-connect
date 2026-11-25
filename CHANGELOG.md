# Changelog

## [0.3.2] - 2026-11-25

### ✨ 新特性 / New Features
- `doctor` 会实际连一次服务器的 SSH：隧道另一端有没有 SSH 服务、主机密钥是否与记录一致、服务器是否接受本机的密钥，用的是连接流程自己的那套检测。诊断不做任何改动：尚未记录的主机密钥不会被记录。此前登录、隧道、域名解析都正常而 SSH 不通时，`doctor` 仍然显示一切正常 / `doctor` now tries the SSH connection itself: whether an SSH service answers behind the tunnel, whether its host key is the one on record, whether the server accepts this machine's key, all by the connect flow's own test. The diagnosis changes nothing: a host key that is not on record yet is not recorded. Until now `doctor` reported that all was well when login, tunnel and name resolution were in order and SSH was not
- `doctor`：其他账户使用同一个 cpolar 登录、而当前账户没有设置 `tunnel.name` 时给出警告，不必等到几条隧道同时在线才发现 / `doctor` warns when other accounts use the same cpolar login and this account has no `tunnel.name`, without waiting for the day several tunnels are online at once
- `doctor` 运行期间显示正在等待哪一步（只在终端里显示，不会出现在管道和日志中） / While it runs, `doctor` says which step it is waiting for (on a terminal only, never in a pipe or a log)
- `doctor`：服务器还不接受该账户的密钥时，接着查首次连接能不能把公钥装上去，给出三种结论之一：本机另有一把服务器已接受的密钥（ssh-agent 或默认密钥文件），首次连接会自动安装（警告）；服务器接受密码登录，首次连接需要输入服务器密码（警告）；两条路都不通，照现在这样连接不上（错误），并给出改用已接受的密钥或手动添加公钥的办法。为此最多再连两次服务器，同样不做任何改动 / `doctor`: when the server does not accept the account's key yet, it goes on to find out whether a first connection can install it, and says one of three things: another key on this machine is accepted (ssh-agent or a default key file) and the first connection installs the key by itself (a warning); the server takes passwords and the first connection asks for the server password (a warning); neither works and connecting cannot come about as things are (an error), with the two ways out: a key the server already accepts, or adding the public key by hand. This takes two more connections to the server at most, which change nothing either
- `doctor --no-ssh`：跳过会连接服务器的检查（“SSH 服务器”“密钥登录”），不向服务器发起任何 SSH 连接；适合定时运行的脚本，或会统计登录尝试的服务器 / `doctor --no-ssh` leaves out the checks that connect to the server ("SSH server", "Key login") and opens no SSH connection to it: for scripts that run often, or servers that count login attempts
- `doctor -f json`：以 JSON 输出诊断结果（此前 `-f json` 被 `doctor` 忽略）。脚本按 `result`（`ok` / `warnings` / `errors`）以及每项检查的 `id` 和 `status`（`ok` / `warning` / `error` / `skipped`）判断，这些取值不随界面语言变化；`name`、`message` 和 `advice` 是给人看的。退出码与表格输出相同。README 列出了全部 `id` / `doctor -f json` prints the diagnosis as JSON (`-f json` used to be ignored by `doctor`). Scripts go by `result` (`ok` / `warnings` / `errors`) and by each check's `id` and `status` (`ok` / `warning` / `error` / `skipped`), which do not follow the interface language; `name`, `message` and `advice` are for people. The exit status is that of the table output. The README lists every `id`
- 新命令 `config set-password`：只询问 cpolar 密码（输入不回显），先向 cpolar 校验再保存；校验不通过就不保存，原来保存的密码保持不变；连不上 cpolar 时照常保存并说明没有经过校验。没有密码、密码文件读不出来、登录被拒绝时，`doctor` 和连接流程给出的命令由重新运行 `init` 改为这一条。`init` 的行为不变 / New command `config set-password`: asks for the cpolar password alone (hidden input) and checks it with cpolar before storing it; a password that is rejected is not stored and the one stored before stays; when cpolar cannot be reached it is stored all the same, with a note that nobody checked. Where a password is missing, cannot be read, or was rejected, `doctor` and the connect flow now name this command instead of a rerun of `init`. `init` itself is unchanged

### 🐛 修复 / Fixes
- `doctor`：`~/.ssh/config` 不是 UTF-8（例如含 GBK 注释），或在中文 Windows 上是带中文注释的 UTF-8 文件时，“SSH 配置”一项不再因解码失败而报错 / `doctor`: the "SSH config" check no longer fails with a decoding error when `~/.ssh/config` is not UTF-8 (GBK comments, say), or is a UTF-8 file with Chinese comments on a Chinese Windows
- `doctor`：私钥文件权限的判断与连接流程一致。可被其他用户读取的私钥（如权限 644）会让连接直接失败，现在报为错误并给出要执行的 `chmod`，不再只是警告；权限 400 的私钥不再被误报 / `doctor`: the private key file's permissions are judged as the connect flow judges them. A key other users can read (mode 644, say) stops a connection, and is now an error with the `chmod` to run instead of a warning; a key with mode 400 is no longer reported
- `doctor`、`status`、`config show`：表格里一行放不下的内容改为折到下一行，不再用“…”截断。此前在 80 列的终端里，隧道地址、密钥路径和提示中的命令会被截掉一部分，中文内容恰好占满一行时还会丢掉最后一个字符。`doctor` 的前两列改为按内容定宽，把宽度留给详情 / `doctor`, `status`, `config show`: what does not fit on a line of a table cell goes on to the next line instead of being cut short with "…". In an 80-column terminal the tunnel address, a key path or the command in a hint used to lose a part, and a line of Chinese that filled the cell exactly lost its last character. The first two columns of `doctor` now take the width of their content and leave the rest to the details
- `doctor`：会让连接直接失败的情况现在都报为错误：没有保存密码、没有隧道在线、`tunnel.name` 指定的隧道不在线、找不到 `ssh` 命令。此前它们只是警告，总结还写着“应该仍可工作”。只有实际连过服务器的 SSH 之后，总结才会说“可以连接” / `doctor`: whatever makes connecting fail outright is now an error: no password stored, no tunnel online, the tunnel named by `tunnel.name` not online, no `ssh` command. They used to be warnings under a summary that said "should still work". The summary says "Ready to connect" only after the SSH connection itself was tried
- `doctor`：处理办法统一列在表格下方，每条命令独占一行，可以整行复制，表格里只写检查结果。关于密码的建议里，命令前后不再带“方式1:”这样的标签和行尾注释（在 cmd 里行尾的 `# …` 不是注释，会被当成参数），设置 `CPOLAR_PASSWORD` 在 Windows 上同时给出 PowerShell 和 cmd 的写法 / `doctor`: what to do about a failed check is listed below the table, every command on a line of its own where it can be copied whole; the table says what was found. In the advice on the password no label such as "Option 1:" precedes a command and no comment follows it (in cmd a trailing `# …` is no comment and is passed on as arguments), and for setting `CPOLAR_PASSWORD` on Windows the PowerShell form is given next to the cmd one
- 连接时，“私钥可被其他用户读取”的报错和“存在多条隧道”的警告之后，处理办法另起一行显示 / When connecting, the error about a key file other users can read and the warning about several tunnels are followed by what to do on a line of its own
- `doctor`：配置文件无法读取（例如 JSON 损坏）时，给出这一项检查结果和处理办法，不再以报错栈结束 / `doctor`: a config file that cannot be read (damaged JSON, say) is reported as a finding with what to do, instead of ending in a traceback
- `doctor`：读取控制台出错时如实报告原因（会话过期、隧道地址无法解析、网络中断），不再一律显示“没有活动隧道”并建议到服务器上启动 cpolar；登录成功后读取隧道时的网络错误不再记在“Cpolar 认证”名下。诊断结束后会退出它自己的 cpolar 登录会话，此前每次运行都把会话留在 cpolar 那边 / `doctor`: when the dashboard cannot be read, the cause is reported as it is (a session that expired, a tunnel address that cannot be parsed, a network failure) instead of "No active tunnel" with the advice to start cpolar on the server; a network failure after a login that worked is no longer listed under "Cpolar authentication". The diagnosis now logs out of its own cpolar session, which it used to leave open on cpolar's side on every run
- `doctor`：“服务器主机密钥”一项现在读取记录本身。文件里只有别的别名的记录时不再显示“已记录”；记录损坏时报为错误（连接也会停在这里），且只报一次 / `doctor`: the "Server host key" check reads the record itself. A file that only holds records of other aliases is no longer "recorded"; a damaged record is an error (connecting stops there too), reported once
- 主机密钥文件里有无法解码的记录时，报错指出是第几行，不再夹带一段 Python 对象的原样输出；`doctor` 对无法读取的 `~/.ssh/config` 使用与连接流程相同的说法 / A record in the host key file that cannot be decoded is reported by its line number, without a Python object printed as it stands; for a `~/.ssh/config` that cannot be read `doctor` uses the connect flow's words
- `status`：登录成功后读取隧道信息出错（会话过期、隧道地址无法解析）时，如实说明是读取隧道信息失败，不再说成“网络异常”。表格里的“隧道”一项在登录成功后不再显示“未知（未认证）”：没有隧道在线时显示“不在线”，读取出错时显示“未知” / `status`: when the tunnel information cannot be read after a login that worked (a session that expired, a tunnel address that cannot be parsed), it says so instead of calling it a "Network error". The "Tunnel" row no longer reads "Unknown (not authenticated)" after a login that worked: "Not online" when no tunnel is online, "Unknown" when the dashboard could not be read
- 已保存的密码文件读不出来（权限不对、内容损坏）时如实报告：连接、`status`、`doctor` 都指出是哪个文件、原因是什么，不再说成“未找到密码”。重新保存密码会替换这个文件（此前遇到无法写入的密码文件，保存也会失败）。`status -f json` 里对应的 `error` 是 `password_unreadable: …` / A stored password file that cannot be read (wrong permissions, damaged content) is reported as that: connecting, `status` and `doctor` name the file and the reason instead of saying that no password was found. Storing the password again replaces the file (which used to fail as well on a password file that could not be written to). In `status -f json` the `error` is `password_unreadable: …`
- `doctor`：“网络连接”一项探测的是该账户登录时实际访问的控制台地址（`cpolar.base_url`），不再是固定的 `www.cpolar.com`；建议里的 `curl`、`ping` 用的也是这个地址（Windows 上给出 `curl.exe`：在 Windows PowerShell 里 `curl` 是另一个命令），超时或返回非 200 状态时写明是哪个地址 / `doctor`: the "Network connectivity" check asks the dashboard the account logs in to (`cpolar.base_url`) instead of the fixed `www.cpolar.com`; the `curl` and `ping` in the advice use that address too (`curl.exe` on Windows: in Windows PowerShell `curl` is another command), and a timeout or a status other than 200 names the address
- 提示里供复制执行的命令一律放在一行的末尾，不加引号，后面不再跟文字或标点（此前像“请先运行 'cpolar-connect -a … init'。”这样的句子，复制时容易带上引号和句号）。给服务器用的命令去掉了行尾的 `# …` 注释（在 zsh 的交互提示符下那不是注释，后面的词会被当成参数），各条命令的用途改由上一行说明。`doctor` 关于凭据的建议不再把三句说明放在命令的位置，试登录的地址改用该账户的 `cpolar.base_url`，密码来自 `CPOLAR_PASSWORD` 时不再建议重新保存 / Commands in hints that are meant to be copied and run end their line, unquoted and with nothing after them (a sentence like "Please run 'cpolar-connect -a … init' first." invited copying the quote and the full stop along). The commands for the server lost their trailing `# …` comments (no comment at an interactive zsh prompt, where the words after it are passed on to the command); what each command is for is said by the line above it. `doctor`'s advice on rejected credentials no longer puts three sentences where commands go, names the account's own `cpolar.base_url` as the place to try the login, and does not suggest storing the password again when it comes from `CPOLAR_PASSWORD`
- 首次连接：本机已有的密钥都不被接受、服务器又不接受密码登录时（云服务器常见），不再要求输入一个不可能起作用的服务器密码，而是先问服务器接受哪些登录方式，随即说明原因和办法 / First connection: when no key on this machine is accepted and the server takes no passwords (common on cloud servers), the user is no longer asked for a server password that cannot work: the server is asked which logins it offers first, and the run ends with the reason and the ways out
- `doctor`：没有做的检查不再从表格里消失。表格固定 13 行、顺序不变，没做的那一项显示 `SKIP` 并写明缺什么（需要 cpolar 密码、需要先登录 cpolar、需要先找到隧道……）；`SKIP` 不算问题，不影响退出码。配置文件读不了时仍只显示那一项 / `doctor`: a check that is not made no longer vanishes from the table. The table has the same 13 rows in the same order on every run, and a check that was not made is shown as `SKIP` with what it lacked (the cpolar password, a login to cpolar, a tunnel...); `SKIP` is no finding and does not affect the exit status. A config file that cannot be read is still shown as that one finding
- 登录 cpolar 或读取隧道的过程中程序自身出错时（例如 cpolar 改了页面结构），不再包装成“认证错误”“隧道错误”，`doctor` 也不再因此建议检查用户名和密码；现在按程序内部错误处理 / A fault of the program itself while logging in to cpolar or reading the tunnel (cpolar changing its pages, say) is no longer wrapped as an "Authentication error" or "Tunnel error", and `doctor` no longer answers it with the advice to check username and password; it is handled as an internal error
- `init` 校验用户名和密码所用的那次 cpolar 登录，校验完即退出，不再把会话留在 cpolar 那边 / The cpolar login by which `init` checks username and password is logged out again once the check is done, instead of being left open on cpolar's side

### 🔧 改进 / Improvements
- ⚠️ 输出契约变化：没有保存密码、没有隧道在线、`tunnel.name` 指定的隧道不在线、找不到 `ssh` 命令这四种情况下，`doctor` 的退出码由 0 变为 1 / Contract change: with no password stored, no tunnel online, the tunnel named by `tunnel.name` not online, or no `ssh` command, `doctor` exits with status 1 instead of 0
- ⚠️ 输出契约变化：`status -f json` 的 `error` 字段里，登录成功后读取隧道信息出错（会话过期、隧道地址无法解析）由 `network_failed: …` 改为新的 `tunnel_failed: …`，`network_failed:` 只用于网络错误；新增 `password_unreadable: …`（密码文件读不出来，此前是 `auth_missing`）；`tunnel_not_found:`、`auth_failed:`、`auth_missing` 不变。README 列出了全部取值 / Contract change: in the `error` field of `status -f json`, a failure to read the tunnel information after a login that worked (a session that expired, a tunnel address that cannot be parsed) is `tunnel_failed: …` (new) instead of `network_failed: …`, which is left to network failures; `password_unreadable: …` is new (a password file that cannot be read, `auth_missing` until now); `tunnel_not_found:`, `auth_failed:` and `auth_missing` are unchanged. The README lists all values
- ⚠️ 输出契约变化：`doctor` 在“密钥未被接受且无法自动安装公钥”时，“密钥登录”一项由 `WARN` 变为 `FAIL`，退出码由 0 变为 1 / Contract change: when the key is not accepted and cannot be installed automatically, `doctor` reports "Key login" as `FAIL` instead of `WARN` and exits with status 1 instead of 0
- ⚠️ `doctor` 表格的行有变化：每项检查固定占一行。`tunnel.name` 指定的隧道不在线时显示在“隧道状态”一行（此前是单独的“隧道名称”行）；密码来自 `CPOLAR_PASSWORD` 且有多个账户时，“密码存储”是一行 `WARN`（此前是 `OK` 和 `WARN` 两行） / The rows of `doctor`'s table changed: every check has one row. A tunnel named by `tunnel.name` that is not online is reported in the "Tunnel status" row (it had a "Tunnel name" row of its own); with the password from `CPOLAR_PASSWORD` and several accounts, "Password storage" is one `WARN` row (it was an `OK` row and a `WARN` row)
- 程序自身的错误（没有任何命令预料到的异常）不再以一屏报错栈结束：只显示一行，写明错误类型、消息和日志文件的位置，报错栈写入日志；使用 `-f json` 时输出 `{"error": "internal_error: …"}`。`doctor` 的某一项检查出现这种错误时，该项显示“这项检查未能完成（程序内部错误）”并按错误计，其余检查照常进行，不再把程序的错误说成对用户环境的诊断结论 / A fault of the program itself (an exception no command expects) no longer ends in a screenful of traceback: one line gives the kind of error, its message and where the log file is, and the traceback goes to the log; with `-f json` the output is `{"error": "internal_error: …"}`. When it happens in one of `doctor`'s checks, that check is shown as "could not be completed (an internal error of the program)" and counts as an error, the other checks run as usual, and the fault is not passed off as a finding about the user's setup

## [0.3.1] - 2026-11-15

### ✨ 新特性 / New Features
- 新增按账户的 `tunnel.name`：按 cpolar 控制台上的隧道名称选择隧道，多台机器可以共用一个 cpolar 账号；存在其他 SSH 隧道、同名隧道或指定的名称不在线时给出提示和修复命令；新增 `config unset` / New per-account `tunnel.name` picks a tunnel by its dashboard name, so several machines can share one cpolar login; other SSH tunnels, same-named tunnels and a name that is not online are reported together with the command that fixes them; new `config unset`
- `ssh.key_path` 可指向已有的无口令 RSA/Ed25519/ECDSA 密钥（RSA、ECDSA 也可以是 PKCS#8 格式）；服务器已经接受该密钥时不再上传 / `ssh.key_path` may point at an existing passphrase-free RSA/Ed25519/ECDSA key (RSA and ECDSA also in PKCS#8 form); nothing is uploaded when the server already accepts it
- 支持在 Windows 服务器上自动安装公钥：默认 shell 是 cmd 或 PowerShell 均可，管理员账户写入 `administrators_authorized_keys`，其他账户写入用户目录下的 `.ssh\authorized_keys` / The public key is installed automatically on Windows servers too: with cmd or PowerShell as the default shell, into `administrators_authorized_keys` for administrator accounts and the profile's `.ssh\authorized_keys` for others
- 连不上服务器时（隧道域名无法解析、端口不通、握手失败）仍把隧道的当前地址写入 `~/.ssh/config`，并在报错后说明；同一账号下有多条候选隧道而未指定 `tunnel.name` 时除外（#3）/ When the server cannot be reached (the tunnel's host name does not resolve, nothing answers, the handshake fails), the tunnel's current address is still written to `~/.ssh/config` and the run says so; not when several tunnels qualify and no `tunnel.name` is set (#3)
- `doctor` 新增“隧道域名解析”检查：有些网络不解析隧道域名（#3）/ `doctor` gains a "Tunnel DNS" check: some networks do not resolve tunnel host names (#3)

### 🔒 安全 / Security
- 主机密钥：一旦有记录，只接受记录中的密钥。此前另一种类型的密钥会被当作首次连接而接受并记录，隧道路径上的任何人都可以借此冒充服务器 / Host keys: once a key is on record, only a key on record is accepted. A key of another type used to be accepted and recorded as on a first connection, which let anyone on the tunnel's path pose as the server
- 主机密钥文件中损坏的记录会报错，不再被跳过 / A damaged record in the host key file is an error instead of being skipped

### 🐛 修复 / Fixes
- 修复服务器不可达、握手失败等情况被当作“首次连接”而要求输入服务器密码的问题；这些情况现在各有明确的报错，服务器不提供密码登录时也会直接说明 / Fix an unreachable server or a failed handshake being taken for a first connection and answered with a prompt for the server password; each now ends in its own clear error, and a server that offers no password login says so
- 隧道域名无法解析时给出专门的提示（原因在本机网络的 DNS），不再建议检查服务器上的 sshd（#3）/ A tunnel host name that does not resolve gets a message of its own (the cause is the local network's DNS) instead of advice about sshd on the server (#3)
- 修复 `~/.ssh/config` 不是 UTF-8（例如含 GBK 注释）或无法读写时崩溃的问题 / Fix crashes when `~/.ssh/config` is not UTF-8 (GBK comments, say) or cannot be read or written
- 公钥上传：公钥始终独占一行（`authorized_keys` 末尾缺少换行时也是如此）；“已安装”按 sshd 的读法判断，不再做子串匹配；登录 shell 是 zsh、dash、csh、tcsh 时同样可用；服务器 60 秒没有回应就放弃 / Public key upload: the key always lands on a line of its own (also when `authorized_keys` lacks a final newline); "already installed" means an entry as sshd reads it, not a substring match; works with zsh, dash, csh and tcsh as the login shell; gives up after 60 seconds without a reply
- Windows 客户端：生成的私钥和新建的 `~/.ssh/config` 能通过 `ssh.exe` 的权限检查（Python ≥ 3.12.4 下，在没有 `~/.ssh` 的机器上首次运行曾以 Permission denied 告终）；旧版本留下的文件会在下次运行时修复 / Windows client: the generated key and a newly created `~/.ssh/config` pass `ssh.exe`'s access check (with Python ≥ 3.12.4, a first run on a machine without `~/.ssh` ended in "Permission denied"); files left by earlier versions are repaired on the next run
- 含空格、引号、`#`、`=`、`%` 的 ssh_config 值会被正确转义 / ssh_config values containing spaces, quotes, `#`, `=` or `%` are rendered so that OpenSSH reads them back unchanged
- `init` 保留它没有问到的设置；消息里出现的命令都带账户名（`-a <账户>`），错误后的提示在静默模式下同样显示 / `init` keeps the settings it does not ask about; every command printed in a message names the account (`-a <name>`), and hints after an error are shown in quiet mode too

### 🔧 改进 / Improvements
- ⚠️ 依赖变化：需要 `paramiko>=3.2`，并显式依赖 `cryptography` / Dependency change: `paramiko>=3.2` is required, and `cryptography` is a declared dependency
- ⚠️ 输出契约变化：`status -f json` 的 `tunnel` 新增 `name` 与 `other_candidates`；直连命令改用 `-o IdentityFile=` 传递密钥 / Contract change: `tunnel` in `status -f json` gains `name` and `other_candidates`; the direct ssh command passes the key as `-o IdentityFile=`
- 新增 GitHub Actions CI：在 Linux、macOS、Windows 上运行测试，并对真实的 sshd（Linux 与 Windows）运行端到端测试 / GitHub Actions CI: the tests run on Linux, macOS and Windows, and end-to-end tests run against real sshd on Linux and Windows

## [0.3.0] - 2026-07-10

### ✨ 新特性 / New Features
- 多账户支持：`cpc use <name>` 粘性切换、`-a` 临时指定（所有命令、前后位置均可）、`cpc list`（顶层别名）与 `cpc account list/remove` 管理 / Multi-account support: sticky `cpc use`, per-invocation `-a` on every command, top-level `cpc list` plus `account list/remove`
- `cpc init -a <name>` 创建新账户并自动切换，SSH 别名自动派生为 `cpolar-<name>` 且全局唯一性校验 / `init -a` creates an account and switches to it; alias derived as `cpolar-<name>` with global uniqueness check
- 新增短入口 `cpc`（与 `cpolar-connect` 等价）/ New short entry point `cpc`
- 账户解析优先级 `-a` > `CPOLAR_ACCOUNT` > 当前账户 > `default` / Resolution: `-a` > `CPOLAR_ACCOUNT` > current > `default`
- 未找到隧道时提示需要在服务器上执行的命令（连接与 status 均生效）/ When no tunnel is found, show the exact commands to run on the server (both connect and status)

### 🔒 安全 / Security
- 账户名四入口统一白名单校验（防路径穿越与 SSH 配置注入）/ Account names validated at all entry points (path traversal & ssh_config injection prevention)
- `ssh_host_alias` 增加格式校验 / `ssh_host_alias` now validated

### 🔧 改进 / Improvements
- 旧版单账户布局自动迁移为 `default` 账户（幂等、可中断续迁、同步改写 ~/.ssh/config 中的 known_hosts 路径）/ Legacy layout migrates automatically into the `default` account (idempotent, interruption-safe, rewrites known_hosts path in ~/.ssh/config)
- ⚠️ 输出契约变化：`config show -f json` 的 `config_dir` 现指向账户目录；`status -f json` 新增顶层 `account` 键 / Contract change: `config_dir` now points at the account dir; `status -f json` gains a top-level `account` key

## [0.2.4] - 2026-07-10

### ✨ 新特性 / New Features
- 主机密钥校验：首次连接记录服务器主机密钥（按 SSH 别名存储于 `~/.cpolar_connect/known_hosts`），之后每次连接校验，防止中间人攻击 / Host key verification: recorded on first connection (keyed by SSH alias in `~/.cpolar_connect/known_hosts`), verified on every connection to prevent MITM attacks
- 新增 `config clear-hostkey` 命令：服务器重装后重置已存主机密钥 / New `config clear-hostkey` command to reset the stored host key after server reinstall
- 首次连接自动尝试已有 SSH 密钥（ssh-agent/默认密钥）上传公钥，成功则无需输入服务器密码 / First connection tries existing SSH keys (agent/default) to install the public key — no server password needed if accepted

### 🔒 安全 / Security
- 生成的 SSH 配置改用 `StrictHostKeyChecking accept-new` + `HostKeyAlias`，不再使用 `StrictHostKeyChecking no` / Generated SSH config now uses `StrictHostKeyChecking accept-new` + `HostKeyAlias` instead of disabling host key checks
- 密码文件以 600 权限原子创建，配置目录收紧为 700 / Password file created atomically with mode 600; config directory tightened to 700
- 公钥上传检查远程命令退出码，失败立即报错并附带原因 / Public key upload now checks remote command exit status and fails fast with the actual error

### 🐛 修复 / Fixes
- 修复 `config set` 传入非法值或未知键时崩溃输出堆栈的问题 / Fix `config set` crashing with a traceback on invalid values or unknown keys
- 修复本地端口为 22xx 的隧道被误判为 SSH 隧道的问题 / Fix tunnels with local port 22xx being misdetected as the SSH tunnel
- 修复登录时网络错误被误报为认证错误的问题 / Fix network errors during login being misreported as authentication errors
- 修复确认提示按 Ctrl+C 被当作接受默认值的问题，现在视为取消 / Fix Ctrl+C at confirmation prompts being treated as accepting the default; now cancels
- 补充缺失的 i18n 文案并新增完整性测试防止再次遗漏 / Add missing i18n messages and a completeness test to prevent regressions

### 🔧 改进 / Improvements
- 移除未使用的 questionary 依赖 / Remove unused questionary dependency
- 登录逻辑去重：init 凭据验证复用 CpolarAuth，支持自定义 base_url / Deduplicate login logic: init credential verification reuses CpolarAuth and respects custom base_url
- doctor 在 Windows 上不再误报私钥权限警告，修正过时的密码提示文案 / doctor no longer false-warns about key permissions on Windows; stale password hint corrected

## [0.2.3] - 2026-01-29

### 🔧 改进 / Improvements
- 移除 keyring 依赖，改用独立密码文件存储 / Remove keyring dependency, use separate password file
- 密码存储于 `~/.cpolar_connect/.password`（权限 600）/ Password stored in `~/.cpolar_connect/.password` (mode 600)

## [0.2.2] - 2026-01-29

### 🐛 修复 / Fixes
- 修复 PyPI 打包配置导致模块无法导入的问题 / Fix PyPI packaging config causing module import failure
- 修复 README 徽章渲染问题 / Fix badge rendering in README

## [0.2.0] - 2026-01-28

### ✨ 新特性 / New Features
- Clack 风格 CLI：全新的步骤式输出风格，更清晰的交互体验 / Clack-style step output for clearer CLI interaction
- init 凭据验证：配置账户时自动验证用户名密码有效性 / Credential verification during init before saving config
- 完整 i18n 支持：`config show`、`config path`、连接摘要等全部支持中英文 / Full i18n support for all commands and outputs

### 🔧 改进 / Improvements
- init 流程优化：密码输入移至步骤1，端口输入错误可重试而非退出 / Improved init UX: password in step 1, port input retry on error
- auto_connect 修复：设置为 true 时跳过连接确认提示 / auto_connect=true now skips confirmation prompt
- CJK 对齐：中英文混合显示时标签自动对齐 / CJK character alignment for mixed language display
- 统一帮助文本：所有命令的 --help 显示中英双语说明 / Bilingual help text for all commands
- 架构优化：输出逻辑统一到 CLI 层，业务模块返回数据 / Output logic unified to CLI layer, business modules return data
- 语言优先级：环境变量 CPOLAR_LANG 优先于配置文件 / CPOLAR_LANG env var takes priority over config file

### 🐛 修复 / Fixes
- 修复 SSH 空闲超时断开问题（添加 ServerAliveInterval） / Fix SSH idle timeout disconnection
- 修复远程桌面隧道被误识别为 SSH 隧道的问题 / Fix remoteDesktop tunnel being detected as SSH tunnel

## [0.1.2] - 2025-12-12

### 🐛 修复 / Fixes
- 修复每次更新 SSH 配置时空行累积的问题 (#1) / Fix empty line accumulation when updating SSH config (#1)
- 修复更新时 Match 块被误删的问题 / Fix Match blocks being incorrectly deleted during updates
- 修复块间空行被吞掉的问题 / Fix blank lines between blocks being consumed

## [0.1.1] - 2025-09-16

### ✨ 改进 / Improvements
- 📊 **状态命令**：`status` 支持“离线（仅本地）”模式；当缺少密码、认证失败或网络异常时，不再报错退出，而是展示本地 SSH 配置与端口转发信息。/ The `status` command now falls back to "offline (local-only)" when password is missing, auth fails, or network issues occur, showing local SSH config instead of exiting with error.
- 🧰 **集中日志**：增加滚动日志，默认写入 `~/.cpolar_connect/logs/cpolar.log`，支持 `CPOLAR_LOG_LEVEL` 和配置项 `log_level`。/ Centralized rotating logging to `~/.cpolar_connect/logs/cpolar.log`, honoring `CPOLAR_LOG_LEVEL` and config `log_level`.
- 🌏 **帮助与提示统一**：命令描述与参数占位（`KEY`/`VALUE`/`LANG`）统一为中英简短风格。/ Unified bilingual help strings and argument placeholders across commands.
- 🪟 **跨平台改进**：`doctor` 的命令检测改为 `shutil.which`，提升 Windows 兼容性。/ `doctor` now uses `shutil.which` for better Windows compatibility.
- 🐛 **调试文件路径**：隧道解析失败时的 HTML 调试文件写入日志目录并带时间戳。/ Tunnel status debug HTML is now saved under the logs directory with timestamps.
- 📝 **编辑器回退**：`config edit` 在未设置 `$EDITOR` 时按平台回退（macOS: `open -e`，Windows: `notepad`，Linux: `nano`）。/ `config edit` falls back to a platform-appropriate editor when `$EDITOR` is unset.
- 🌐 **语言选项精简**：语言仅支持 `zh/en`。/ Language selection simplified to `zh/en` only.

## [0.1.0] - 2025-01-19

### 🎉 发布 / Release
- 首个稳定版本 / First stable release

### ✨ 主要特性 / Key Features
- 🚀 cpolar 隧道自动管理与 SSH 连接 / cpolar tunnel automation and SSH integration
- 🌏 双语界面（zh/en）/ Bilingual UI (zh/en)
- 🏥 诊断工具 `doctor` / Diagnostic tool `doctor`
- 🔐 密码管理（环境变量与系统密钥环）/ Password management (env var + keyring)
- ⚙️ 配置管理命令集 / Full config management commands

### 🔧 改进 / Improvements
- 🚨 更清晰的错误提示（SSH 认证失败给出修复建议）/ Clearer error messages with actionable hints for SSH auth failures
- ⏱️ SSH 连接超时提升至 30 秒 / SSH connection timeout increased to 30s
- 📊 状态显示优化，减少不必要提示 / Status display improvements
- 🔧 配置输入解析增强（端口、布尔值）/ Config input parsing hardening (ports, booleans)
- 📝 修复密码输入被 spinner 覆盖的问题 / Fixed spinner obscuring password prompt

## [0.1.0.dev1] - 2025-01-19

### ✨ 改进 / Improvements
- 🔐 密码管理优化：优先使用环境变量，避免 macOS 钥匙串弹窗 / Prefer env var to avoid macOS keychain prompts
- 🚨 错误提示增强：SSH 认证失败提供更明确指引 / Clearer, actionable SSH auth errors
- ⏱️ 超时提升：SSH 连接超时调至 30s / SSH connection timeout increased to 30s
- 📊 状态显示优化：减少不必要的权限提示 / Status display tuned to reduce keychain prompts

### 🐛 修复 / Fixes
- 用户名错误时的提示更清晰 / Clearer message when server username is incorrect
- 降低 macOS 钥匙串反复授权的频率 / Reduced repeated keychain authorization prompts on macOS

## [0.1.0.dev0] - 2025-01-18

### 🎉 初始发布 / Initial Release
- 🚀 cpolar 隧道自动管理与 SSH 连接 / cpolar tunnel automation and SSH integration
- 🌏 双语支持（zh/en）/ Bilingual support (zh/en)
- 🏥 诊断工具 `doctor` / Diagnostic tool `doctor`
- 🔑 密码管理（环境变量 + 系统密钥环）/ Password management (env var + keyring)
- ⚙️ 配置管理命令集 / Config management commands
