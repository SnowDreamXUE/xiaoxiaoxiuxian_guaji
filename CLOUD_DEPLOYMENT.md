# 云服务器部署文档

本文用于在一台 Linux 云服务器上部署小小修仙挂机机器人。推荐将 NapCat 和本项目部署在同一台服务器上：NapCat 负责登录 QQ 并提供 OneBot v11 正向 WebSocket，本项目负责连接 WebSocket、发送游戏指令和解析「小小」的回复。

如果使用宝塔面板，请改看：[宝塔面板部署文档](BAOTA_DEPLOYMENT.md)。两份文档的 Python 运行版本均固定为 `3.11.x`。

## 1. 部署拓扑

~~~text
QQ 服务器
   │
   └── NapCat（登录挂机号，提供 OneBot v11 正向 WS）
           │ ws://127.0.0.1:3001
           └── xiuxian_bot（本项目，Python + websockets）
                   │
                   └── 修仙群：接收「小小」回复、执行每日任务
~~~

同机部署时，WebSocket 不需要暴露到公网，优先使用：

~~~text
ws://127.0.0.1:3001
~~~

如果 NapCat 和脚本位于不同容器，`127.0.0.1` 指向的是脚本容器自身，应改为 NapCat 的容器服务名或同一内网地址。如果必须跨服务器连接，使用云厂商私有网络、VPN 或安全组白名单，不建议把未加密的 `ws://` 端口直接开放给公网。

## 2. 服务器准备

### 2.1 推荐配置

- 系统：Ubuntu 22.04/24.04 LTS 或其他常见 Linux 发行版
- 架构：x86_64
- 配置：至少 2 vCPU、2 GB 内存；同时运行 NapCat 时建议 4 GB 内存
- 磁盘：预留至少 10 GB，日志和 NapCat 运行文件会持续占用空间
- 网络：能够访问 QQ/NapCat 依赖的网络服务
- 权限：拥有 `sudo` 权限，能够配置防火墙和 systemd

登录服务器后先确认时间和版本：

~~~bash
uname -m
cat /etc/os-release
timedatectl
~~~

将时区设置为东八区。项目的每日任务使用服务器本地时间：

~~~bash
sudo timedatectl set-timezone Asia/Shanghai
timedatectl
~~~

### 2.2 安装基础软件

Ubuntu 示例：

~~~bash
sudo apt update
sudo apt install -y python3.11 python3.11-venv python3-pip ca-certificates curl git unzip ufw
python3.11 --version
~~~

本项目运行时固定使用 Python `3.11.x`，例如 `3.11.9`；不要使用 3.10、3.12 或系统默认的其他版本。若当前发行版软件源没有 `python3.11`，请先使用云厂商镜像、系统可用的软件源或 Python 版本管理工具安装 3.11.x，再继续后续步骤。

### 2.3 配置防火墙和云安全组

同机部署时只需要对外开放 SSH；NapCat 的 3001 端口只供本机访问：

~~~bash
sudo ufw allow OpenSSH
sudo ufw deny 3001/tcp
sudo ufw enable
sudo ufw status verbose
~~~

云厂商安全组也应遵循相同原则：

| 端口 | 来源 | 用途 |
|---|---|---|
| 22/tcp | 管理员固定 IP（推荐） | SSH 管理 |
| 3001/tcp | 不开放公网 | 同机 NapCat WebSocket |
| 3001/tcp | 仅脚本服务器私网 IP | NapCat 与脚本分机部署 |

如果 NapCat 使用 Docker，请避免使用 `-p 3001:3001` 将端口绑定到所有公网网卡；同机脚本可绑定为 `127.0.0.1:3001:3001`，具体端口映射以 NapCat 镜像说明为准。

## 3. 部署 NapCat

NapCat 的安装方式会随 QQ、容器和发行版变化，本文只规定本项目所需的连接结果；安装 NapCat 本身请以你当前使用的 NapCat 官方安装说明为准。

安装并登录后完成以下设置：

1. 使用专门的挂机号登录 QQ，并确认该账号已加入修仙群。
2. 确认游戏机器人「小小」也在同一个群中。
3. 在 NapCat WebUI 的网络配置中新增 **OneBot v11 正向 WebSocket 服务器**。
4. 同机部署时监听地址优先设为 `127.0.0.1`；如果 NapCat 在独立容器或独立服务器，监听地址需要能够被脚本所在环境访问。
5. 端口使用 `3001`，或改成其他未占用端口。
6. 建议设置 access token，并把同一个 token 填入项目的 `config.json`。
7. 保存配置并重启 NapCat，确认 WebSocket 服务已监听。

检查本机监听情况：

~~~bash
sudo ss -lntp | grep 3001
~~~

如果显示 `127.0.0.1:3001`，说明只接受本机连接；如果显示 `0.0.0.0:3001`，说明所有网卡都在监听，必须用防火墙和云安全组限制来源。

如果脚本与 NapCat 分机部署，从脚本服务器测试 TCP 连通性：

~~~bash
nc -vz NAPCAT_PRIVATE_IP 3001
~~~

TCP 能连通只代表端口可达，不代表 token、OneBot 协议或 NapCat 配置正确。

## 4. 上传和安装项目

以下以 `/opt/xiuxian` 为项目目录、`xiuxian` 为专用运行用户。项目也可以放在其他目录，但后续命令中的路径必须保持一致。

### 4.1 创建运行用户和目录

~~~bash
sudo useradd --system --create-home --home-dir /opt/xiuxian --shell /usr/sbin/nologin xiuxian
sudo mkdir -p /opt/xiuxian
sudo chown -R xiuxian:xiuxian /opt/xiuxian
~~~

### 4.2 上传文件

将以下内容上传到 `/opt/xiuxian`：

~~~text
run.py
requirements.txt
config.example.json
xiuxian_bot/
~~~

可以使用 `scp` 上传已有本地目录，也可以在服务器上使用 Git 拉取项目。不要上传本地 `.venv/`、`__pycache__/`、日志和包含真实 QQ/token 的 `config.json`。

上传后检查入口：

~~~bash
sudo -u xiuxian find /opt/xiuxian -maxdepth 2 -type f | sort
~~~

### 4.3 创建虚拟环境并安装依赖

~~~bash
sudo -u xiuxian python3.11 -m venv /opt/xiuxian/.venv
sudo -u xiuxian /opt/xiuxian/.venv/bin/python -m pip install --upgrade pip
sudo -u xiuxian /opt/xiuxian/.venv/bin/pip install -r /opt/xiuxian/requirements.txt
~~~

当前项目运行依赖主要是 `websockets`。使用虚拟环境可以避免与系统 Python 或其他项目的依赖版本互相影响。

## 5. 配置项目

复制示例配置：

~~~bash
sudo -u xiuxian cp /opt/xiuxian/config.example.json /opt/xiuxian/config.json
sudo -u xiuxian chmod 600 /opt/xiuxian/config.json
~~~

编辑配置：

~~~bash
sudo -u xiuxian nano /opt/xiuxian/config.json
~~~

同机 NapCat 的最小配置示例：

~~~json
{
  "ws_url": "ws://127.0.0.1:3001",
  "access_token": "请替换为NapCat中的token",
  "group_id": 123456789,
  "self_qq": 987654321,
  "bot_qq": 111222333,
  "admin_qq": 987654321,
  "captcha_notify_mode": "group",
  "daily_hour": 8,
  "market_monitor": true,
  "send_interval": 2.0,
  "reply_timeout": 60,
  "debug": false,
  "log_file": "log/xiuxian_bot.log",
  "log_backup_days": 30
}
~~~

配置字段说明：

| 字段 | 说明 |
|---|---|
| `ws_url` | NapCat 正向 WS 地址。同机为 `ws://127.0.0.1:3001`；分机时使用 NapCat 私网地址或容器服务名 |
| `access_token` | 必须与 NapCat 完全一致；NapCat 未设置 token 时留空 |
| `group_id` | 修仙群群号，必须是数字 |
| `self_qq` | 挂机 QQ 号。启动后脚本会调用 `get_login_info`，发现不一致时自动校正内存中的值 |
| `bot_qq` | 游戏机器人「小小」的 QQ 号。填写后只处理它的 @回复，降低误触发概率 |
| `admin_qq` | 验证码通知接收人。建议填写管理员或挂机号本人 |
| `captcha_notify_mode` | 验证码通知方式：`group` 在群聊 @ 管理员，`private` 私聊 `admin_qq`；默认 `group` |
| `daily_hour` | 每日流程触发小时，默认 `8`，使用服务器本地时间 |
| `market_monitor` | 是否在启动时开启坊市监控，默认 `true` |
| `send_interval` | 主动发消息的最小间隔，默认 `2.0` 秒；不要随意调得过低 |
| `reply_timeout` | 普通指令等待回复秒数，默认 `60` |
| `debug` | 首次部署可设为 `true`，稳定运行后建议改为 `false` |
| `log_file` | 日志文件路径，相对于项目目录解析 |
| `log_backup_days` | 日志保留天数，默认 `30` |

注意：配置文件含有群号、QQ 号和 token，不要提交到公开仓库。修改后检查 JSON 格式：

~~~bash
/opt/xiuxian/.venv/bin/python -m json.tool /opt/xiuxian/config.json >/dev/null
echo $?
~~~

输出 `0` 才表示 JSON 语法正确。

## 6. 首次前台启动

先不要立即配置后台守护，前台启动可以最快确认连接、登录号和群消息链路：

~~~bash
cd /opt/xiuxian
sudo -u xiuxian .venv/bin/python run.py
~~~

正常启动日志应依次接近以下内容：

~~~text
已连接 NapCat：ws://127.0.0.1:3001
NapCat 登录号：...
等待 5 秒让连接稳定后开始…
~~~

随后脚本会执行一次状态驱动的每日流程，并等待下一次定时任务。确认无误后按 `Ctrl+C` 停止。

建议在群内检查：

1. 挂机号能看到「小小」的回复。
2. 「小小」回复中 @ 到挂机号时，日志能看到收到消息。
3. 收到“灵界离线储存还有……达到上限”提醒时，日志出现“灵界离线储存上限提醒”，并发送 `挖灵石`。
4. 触发表情验证码时，按 `captcha_notify_mode` 向 `admin_qq` 发送群聊或私聊通知；人工完成验证后任务继续。

## 7. 使用 systemd 常驻运行

前台验证通过后，使用 systemd 自动启动、异常重启和开机运行。

创建服务文件：

~~~bash
sudo nano /etc/systemd/system/xiuxian.service
~~~

写入：

~~~ini
[Unit]
Description=Xiuxian QQ idle bot
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=xiuxian
Group=xiuxian
WorkingDirectory=/opt/xiuxian
ExecStart=/opt/xiuxian/.venv/bin/python /opt/xiuxian/run.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
~~~

加载并启动：

~~~bash
sudo systemctl daemon-reload
sudo systemctl enable --now xiuxian.service
sudo systemctl status xiuxian.service --no-pager
~~~

查看实时日志：

~~~bash
sudo journalctl -u xiuxian.service -f
~~~

查看项目自己的日志：

~~~bash
tail -f /opt/xiuxian/log/xiuxian_bot.log
~~~

常用运维命令：

~~~bash
sudo systemctl restart xiuxian.service
sudo systemctl stop xiuxian.service
sudo systemctl start xiuxian.service
sudo systemctl is-active xiuxian.service
~~~

NapCat 如果也由 systemd 管理，服务名可能因安装方式不同而不同。确认 NapCat 的服务名后，可以把 `After=` 改成同时依赖 NapCat；即使不配置依赖，本项目也会在 NapCat 断线时自动重连。

## 8. 更新项目

更新前先停止机器人，避免更新过程中同时运行两个实例：

~~~bash
sudo systemctl stop xiuxian.service
~~~

备份配置和当前日志：

~~~bash
sudo -u xiuxian cp /opt/xiuxian/config.json /opt/xiuxian/config.json.backup
sudo -u xiuxian cp -a /opt/xiuxian/log /opt/xiuxian/log.backup
~~~

上传新代码或执行 Git 更新后，重新安装依赖并启动：

~~~bash
sudo -u xiuxian /opt/xiuxian/.venv/bin/pip install -r /opt/xiuxian/requirements.txt
sudo systemctl start xiuxian.service
sudo systemctl status xiuxian.service --no-pager
~~~

如果更新包含新的配置字段，手动对照 `config.example.json` 补齐；不要直接覆盖已有 `config.json`，以免丢失真实配置。

## 9. 备份与安全

- `config.json` 包含 access token、QQ 号和群号，只允许运行用户读取：`chmod 600 config.json`。
- 不要把 `config.json`、日志、`.venv/` 上传到公开仓库或公开网盘。
- NapCat 登录号建议使用专门的挂机号，不要使用日常主账号。
- 正向 WebSocket 优先监听回环地址或私网地址；如果确需公网连接，至少限制安全组来源并设置 token，优先放在 VPN 或反向代理之后。
- 定期检查 `/opt/xiuxian/log`、NapCat 日志和磁盘使用量：`df -h`。
- 备份时主要保留 `config.json` 和必要的 NapCat 配置；日志按需保留，避免无限增长。

## 10. 故障排查

### 10.1 服务启动后立即退出

~~~bash
sudo systemctl status xiuxian.service --no-pager -l
sudo journalctl -u xiuxian.service -n 100 --no-pager
~~~

常见原因：路径写错、虚拟环境未创建、依赖未安装、`config.json` 不存在或 JSON 格式错误。

### 10.2 `NapCat 当前未连接` 或连接超时

按顺序检查：

~~~bash
sudo ss -lntp | grep 3001
nc -vz 127.0.0.1 3001
~~~

然后确认：

- NapCat 正向 WebSocket 已启用，而不是反向 WebSocket。
- `ws_url` 的协议、地址和端口正确。
- NapCat 与脚本分机时，没有误写 `127.0.0.1`。
- access token 完全一致，包含大小写和空格差异。
- 云安全组、UFW、Docker 端口映射允许脚本服务器访问。

### 10.3 已连接但收不到「小小」回复

- 检查 `group_id` 是否为正确的修仙群。
- 检查挂机号是否仍在群中并能看到群消息。
- 检查 `bot_qq` 是否填写成了「小小」的 QQ 号；填写错误会过滤回复。
- 首次排查时将 `debug` 改为 `true`，查看日志中的 `at_me`、`user_id` 和消息文本。
- 确认 NapCat 的消息事件为群消息，且 OneBot 账号与 `self_qq` 一致。

### 10.4 8 点任务没有执行

~~~bash
timedatectl
sudo systemctl is-active xiuxian.service
tail -n 100 /opt/xiuxian/log/xiuxian_bot.log
~~~

重点检查时区、进程存活状态和当天是否已经执行过。脚本启动时会立即执行一次每日流程，不必等待第二天验证连接。

### 10.5 收到离线储存提醒但没有发送「挖灵石」

该监听要求消息满足以下条件：

- 消息 @ 到挂机号，因此 `at_me` 必须为真。
- 如果填写了 `bot_qq`，消息发送者必须是该 QQ。
- 文本同时包含「灵界离线储存还有」和「达到上限」。

检查日志是否出现：

~~~text
收到灵界离线储存上限提醒，发送「挖灵石」
~~~

如果日志出现验证码提示，应先按验证码流程人工处理；验证期间脚本会拦截新的主动指令，避免触发更多验证。

### 10.6 触发表情验证码

这是游戏侧的人工验证，不是 Python 或 WebSocket 连接故障。脚本会：

1. 识别验证码文本。
2. 按 `captcha_notify_mode` 在群聊 @ `admin_qq` 或私聊 `admin_qq` 通知人工点击。
3. 暂停新的主动指令，最多等待 10 分钟。
4. 检测到包含「奖励」和「灵石」的通过消息后，恢复被中断的任务。

如果没有收到通知，检查 `admin_qq`、`captcha_notify_mode`、管理员是否有私聊权限，以及日志文件权限。

## 11. 上线检查清单

- [ ] 服务器时区为 `Asia/Shanghai`。
- [ ] NapCat 已登录专用挂机号，账号已加入修仙群。
- [ ] 「小小」与挂机号在同一个群。
- [ ] NapCat 已启用 OneBot v11 正向 WebSocket。
- [ ] 同机连接使用 `127.0.0.1`，分机连接使用私网地址。
- [ ] `access_token`、`group_id`、`self_qq`、`bot_qq`、`admin_qq` 已核对。
- [ ] `config.json` 权限为 `600`，没有提交到公开仓库。
- [ ] 前台启动已看到 NapCat 连接和登录号日志。
- [ ] systemd 服务已设置开机启动并能自动重启。
- [ ] 云安全组没有将 3001 无限制暴露到公网。
- [ ] 已验证普通指令、验证码处理和「挖灵石」监听。
