# 宝塔面板部署文档

本文适用于在 Linux 云服务器的宝塔面板中部署小小修仙挂机机器人。项目是常驻运行的 Python 命令行程序，不是 HTTP 网站；宝塔负责提供 Python 3.11.x 运行环境、进程守护和日志入口。

推荐拓扑：

~~~text
NapCat（挂机 QQ + OneBot v11 正向 WS）
        │
        │ 同机：ws://127.0.0.1:3001
        │ 分机：私网地址
        ▼
宝塔服务器上的 xiuxian_bot
        │
        ▼
修仙群中的「小小」
~~~

## 1. 版本和目录约定

### 1.1 固定版本要求

- Python：必须使用 3.11.x，例如 3.11.9
- 不要使用 Python 3.10、3.12 或宝塔系统默认的其他版本
- 项目依赖：requirements.txt 中的 websockets
- 系统时区：Asia/Shanghai
- 项目目录：/www/xiuxian_bot
- 运行用户：优先使用宝塔项目默认的 www，不要使用 root 长期运行

宝塔不同版本的菜单名称可能是“Python 项目管理器”“Python 项目”或“Python 版本管理器”，但核心配置项相同：Python 版本、项目目录、启动文件、依赖文件、运行用户和启动方式。

### 1.2 文件目录

最终目录应至少包含：

~~~text
/www/xiuxian_bot/
├── run.py
├── requirements.txt
├── config.example.json
├── config.json
├── xiuxian_bot/
│   ├── __init__.py
│   ├── bot.py
│   ├── config.py
│   ├── log_setup.py
│   ├── main.py
│   ├── napcat.py
│   └── parsers.py
└── log/
~~~

不要上传或提交：

- .venv/
- __pycache__/
- *.pyc
- 运行日志
- 真实的 config.json 到公开仓库

## 2. 服务器准备

### 2.1 推荐配置

- Ubuntu 22.04/24.04 LTS 或宝塔支持的其他 Linux 发行版
- 至少 2 vCPU、2 GB 内存；NapCat 与机器人同机时建议 4 GB 内存
- 至少 10 GB 可用磁盘空间
- 具有服务器 SSH 和宝塔管理员权限
- 云服务器能够访问 QQ/NapCat 需要的网络

SSH 登录后确认系统和时间：

~~~bash
uname -m
cat /etc/os-release
timedatectl
~~~

设置东八区：

~~~bash
sudo timedatectl set-timezone Asia/Shanghai
timedatectl
~~~

### 2.2 安装基础工具

可在宝塔“软件商店”安装，也可以 SSH 执行：

~~~bash
sudo apt update
sudo apt install -y ca-certificates curl unzip git ufw
~~~

CentOS、Rocky、AlmaLinux 等系统请使用对应的 dnf 或 yum 命令。不要为了安装 Python 3.11.x 而替换系统 Python，优先通过宝塔的 Python 版本管理功能增加 3.11.x。

## 3. 在宝塔安装 Python 3.11.x

### 3.1 使用宝塔 Python 版本管理器

1. 登录宝塔面板。
2. 打开“软件商店”。
3. 搜索并安装 Python 项目管理器、Python 版本管理器或名称相近的 Python 管理插件。
4. 在 Python 版本列表中安装 3.11.x，建议选择当前可用的最新 3.11 补丁版本，例如 3.11.9。
5. 等待编译或安装完成，不要只安装系统自带的 python3。
6. 记录宝塔显示的 Python 3.11.x 解释器路径。

宝塔面板显示的解释器路径可能因版本和插件不同而变化，不要直接照抄其他服务器的路径。常见形式包括：

~~~text
/www/server/pyporject_evn/versions/3.11.x/bin/python
/www/server/python_manager/versions/3.11.x/bin/python
~~~

以面板实际显示的路径为准。

### 3.2 用命令确认版本

将下面的 /path/to/python3.11 替换为宝塔面板显示的实际路径：

~~~bash
PYTHON311=/path/to/python3.11
"$PYTHON311" --version
"$PYTHON311" -c 'import sys; print(sys.executable); print(sys.version)'
~~~

输出必须以 Python 3.11. 开头，例如：

~~~text
Python 3.11.9
~~~

如果输出为 3.10、3.12 或找不到文件，先修正 Python 环境，不要继续创建项目。

## 4. 配置 NapCat

NapCat 可以和宝塔部署在同一台服务器，也可以部署在另一台服务器。

### 4.1 同机部署

在 NapCat WebUI 中：

1. 打开网络配置。
2. 新建 OneBot v11 正向 WebSocket 服务器。
3. 监听地址设置为 127.0.0.1。
4. 端口使用 3001，或选择其他未占用端口。
5. 设置 access token，并记录该 token。
6. 保存后重启 NapCat。

项目配置使用：

~~~text
ws://127.0.0.1:3001
~~~

确认监听：

~~~bash
sudo ss -lntp | grep 3001
~~~

同机监听为 127.0.0.1:3001 时，不需要在宝塔安全组或云安全组开放 3001 端口。

### 4.2 分机部署

如果 NapCat 在另一台服务器或独立容器：

- ws_url 不能写 127.0.0.1
- 使用 NapCat 所在机器的私网 IP 或容器服务名
- 云安全组只允许宝塔服务器的私网 IP 访问 3001
- NapCat token 与项目 config.json 必须完全一致
- 不建议把未加密的 ws:// 端口开放到公网

从宝塔服务器测试：

~~~bash
nc -vz NAPCAT_PRIVATE_IP 3001
~~~

### 4.3 账号和群要求

确认以下条件：

- NapCat 已登录专用挂机号
- 挂机号已加入修仙群
- 游戏机器人「小小」已加入同一个群
- group_id 是正确的修仙群群号
- bot_qq 是「小小」的 QQ 号
- self_qq 是挂机号 QQ
- admin_qq 是能够接收验证码通知的管理员 QQ；`captcha_notify_mode` 可设为 `group`（群聊 @）或 `private`（私聊）

## 5. 上传项目文件

### 5.1 创建项目目录

在宝塔“文件”中创建：

~~~text
/www/xiuxian_bot
~~~

也可以通过 SSH 创建并设置权限：

~~~bash
sudo mkdir -p /www/xiuxian_bot
sudo chown -R www:www /www/xiuxian_bot
~~~

如果服务器没有 www 用户，请在宝塔“网站/项目运行用户”中确认实际用户，再用实际用户名替换 www。

### 5.2 上传文件

通过宝塔“文件”上传：

~~~text
run.py
requirements.txt
config.example.json
xiuxian_bot/
~~~

不要上传本地 Windows 的 .venv。Windows 虚拟环境中的解释器不能直接用于 Linux。

上传后检查目录：

~~~bash
find /www/xiuxian_bot -maxdepth 2 -type f | sort
~~~

设置项目权限：

~~~bash
sudo chown -R www:www /www/xiuxian_bot
sudo find /www/xiuxian_bot -type d -exec chmod 755 {} \;
sudo find /www/xiuxian_bot -type f -exec chmod 644 {} \;
~~~

## 6. 创建 Python 3.11.x 环境

宝塔面板常见有两种方式，二选一，不要同时创建两个机器人进程。

### 6.1 方式 A：使用宝塔 Python 项目管理器

在“Python 项目”或“Python 项目管理器”中点击“添加项目”：

| 配置项 | 值 |
|---|---|
| 项目名称 | xiuxian_bot |
| 项目路径 | /www/xiuxian_bot |
| Python 版本 | 3.11.x |
| 启动文件 | run.py |
| 启动方式 | 命令行/普通脚本 |
| 依赖文件 | /www/xiuxian_bot/requirements.txt |
| 运行用户 | www |
| 自动启动 | 开启 |
| 自动重启 | 开启 |

不同宝塔版本的“启动文件”字段可能叫“启动脚本”，“命令行项目”可能叫“普通项目”。含义相同：必须执行项目根目录下的 run.py，不能把 xiuxian_bot/main.py 当作启动文件。

如果面板有“启动命令”字段，填写：

~~~text
run.py
~~~

如果面板要求填写完整命令，填写：

~~~text
python run.py
~~~

这里的 python 必须来自项目选择的 Python 3.11.x 环境。保存后先不要启动，先安装依赖和配置文件。

### 6.2 方式 B：手动创建虚拟环境

如果宝塔项目管理器不能正确选择 3.11.x，使用宝塔显示的解释器手动创建环境。将 /path/to/python3.11 替换为实际路径：

~~~bash
PYTHON311=/path/to/python3.11
sudo -u www "$PYTHON311" -m venv /www/xiuxian_bot/.venv
sudo -u www /www/xiuxian_bot/.venv/bin/python --version
sudo -u www /www/xiuxian_bot/.venv/bin/pip install --upgrade pip
sudo -u www /www/xiuxian_bot/.venv/bin/pip install -r /www/xiuxian_bot/requirements.txt
~~~

版本检查必须输出 Python 3.11.x。在宝塔项目配置中：

- Python 解释器选择 /www/xiuxian_bot/.venv/bin/python
- 启动文件选择 /www/xiuxian_bot/run.py
- 工作目录选择 /www/xiuxian_bot
- 启动命令使用 python run.py

如果面板不能选择自建解释器，可使用后文的 Supervisor 方式。

### 6.3 安装依赖

如果使用方式 A，在项目的“依赖管理”或“安装依赖”中选择：

~~~text
/www/xiuxian_bot/requirements.txt
~~~

也可以在 SSH 中使用宝塔项目对应的 Python 3.11.x 解释器安装：

~~~bash
/path/to/python3.11 -m pip install -r /www/xiuxian_bot/requirements.txt
~~~

安装完成后检查：

~~~bash
/path/to/python3.11 -c 'import websockets; print(websockets.__version__)'
~~~

不要使用系统 pip 代替项目解释器的 pip，否则依赖可能被安装到错误的 Python 版本。

## 7. 创建和保护配置文件

复制示例配置：

~~~bash
sudo -u www cp /www/xiuxian_bot/config.example.json /www/xiuxian_bot/config.json
sudo -u www chmod 600 /www/xiuxian_bot/config.json
~~~

编辑：

~~~bash
sudo -u www nano /www/xiuxian_bot/config.json
~~~

同机 NapCat 示例：

~~~json
{
  "ws_url": "ws://127.0.0.1:3001",
  "access_token": "与NapCat完全一致的token",
  "group_id": 123456789,
  "self_qq": 987654321,
  "bot_qq": 111222333,
  "admin_qq": 987654321,
  "captcha_notify_mode": "group",
  "daily_hour": 8,
  "market_monitor": true,
  "send_interval": 2.0,
  "reply_timeout": 60,
  "debug": true,
  "log_file": "log/xiuxian_bot.log",
  "log_backup_days": 30
}
~~~

首次调试建议 debug 使用 true，确认消息链路正常后改为 false。

检查 JSON：

~~~bash
/path/to/python3.11 -m json.tool /www/xiuxian_bot/config.json >/dev/null
echo $?
~~~

输出 0 才表示格式正确。配置文件包含 QQ 号、群号和 token，不要设置为 777 或放进公开下载目录。

## 8. 首次启动和验证

### 8.1 面板启动

在宝塔 Python 项目列表中点击“启动”，查看项目日志或日志文件：

~~~bash
tail -f /www/xiuxian_bot/log/xiuxian_bot.log
~~~

正常情况下可以看到接近以下内容：

~~~text
已连接 NapCat：ws://127.0.0.1:3001
NapCat 登录号：...
等待 5 秒让连接稳定后开始…
~~~

### 8.2 命令行启动验证

如果面板日志没有内容，先停止面板项目，再用实际 Python 3.11.x 环境前台启动：

~~~bash
cd /www/xiuxian_bot
sudo -u www /www/xiuxian_bot/.venv/bin/python run.py
~~~

如果使用面板管理器提供的解释器：

~~~bash
cd /www/xiuxian_bot
sudo -u www /path/to/python3.11 run.py
~~~

按 Ctrl+C 停止前台进程。验证结束后只能选择一种方式长期运行，不能让面板项目和前台命令同时启动。

### 8.3 群内验证项目

依次确认：

1. 启动日志显示 NapCat WebSocket 连接成功。
2. 日志显示正确的 NapCat 登录号。
3. 挂机号能够看到「小小」的群消息。
4. 普通日常指令能收到回复。
5. 收到“灵界离线储存还有……达到上限”时发送 挖灵石。
6. 触发表情验证码时，按 `captcha_notify_mode` 向 admin_qq 发送群聊或私聊通知，人工通过后任务恢复。
7. 服务器重启后，宝塔项目能够自动启动。

## 9. 宝塔项目守护

在 Python 项目管理器中确认：

- 自动启动已开启
- 自动重启已开启
- 重启间隔不要设置为 0 秒，建议 5 至 10 秒
- 项目运行用户为 www 或其他专用非 root 用户
- 工作目录为 /www/xiuxian_bot
- Python 解释器为 3.11.x
- 没有重复的旧项目或 SSH 前台进程

项目重启命令以宝塔面板按钮为准。需要 SSH 时，可先查看进程：

~~~bash
ps -ef | grep -E 'run.py|xiuxian_bot' | grep -v grep
~~~

不要直接用 kill -9 作为日常重启方式；优先在宝塔项目页点击停止和启动，让进程管理器正确回收子进程。

## 10. 面板无法运行普通脚本时：Supervisor 备用方案

部分宝塔环境的 Python 项目管理器偏向 Web 项目，无法正确运行不监听 HTTP 端口的普通脚本。这时可以使用宝塔“Supervisor 管理器”。

### 10.1 安装 Supervisor

在宝塔“软件商店”搜索并安装 Supervisor 管理器。安装后点击“添加守护进程”。

配置参考：

| 配置项 | 值 |
|---|---|
| 名称 | xiuxian_bot |
| 启动用户 | www |
| 运行目录 | /www/xiuxian_bot |
| 启动命令 | /www/xiuxian_bot/.venv/bin/python /www/xiuxian_bot/run.py |
| 自动启动 | 是 |
| 自动重启 | 是 |
| 重试间隔 | 10 秒 |
| 日志目录 | /www/xiuxian_bot/log |

如果没有手动虚拟环境，则把启动命令中的 Python 路径替换为宝塔实际的 3.11.x 解释器：

~~~text
/path/to/python3.11 /www/xiuxian_bot/run.py
~~~

### 10.2 Supervisor 命令行检查

~~~bash
sudo supervisorctl status
sudo supervisorctl restart xiuxian_bot
sudo supervisorctl tail -f xiuxian_bot
~~~

Supervisor 与宝塔 Python 项目管理器只能启用一个。两个都启动会同时向同一个群发送指令，导致回复串扰和重复操作。

## 11. 防火墙和宝塔安全

### 11.1 同机部署

同机 NapCat 只监听回环地址时，不需要开放 3001：

~~~bash
sudo ss -lntp | grep 3001
sudo ufw allow OpenSSH
sudo ufw deny 3001/tcp
sudo ufw status verbose
~~~

宝塔“安全”页面中：

- 只开放 SSH 所需端口和确实使用的管理端口
- 不要把 3001 无限制开放到公网
- 如果使用宝塔面板，限制面板端口的来源 IP
- 云安全组与宝塔防火墙都要检查，任一层开放都可能暴露端口

### 11.2 分机部署

如果 NapCat 在另一台服务器，只允许宝塔服务器的私网 IP 访问 3001。不要使用“来源任意”的安全组规则。

## 12. 更新、备份和恢复

### 12.1 更新前

在宝塔项目页点击停止，确认没有重复进程：

~~~bash
ps -ef | grep -E 'run.py|xiuxian_bot' | grep -v grep
~~~

备份配置：

~~~bash
sudo -u www cp /www/xiuxian_bot/config.json /www/xiuxian_bot/config.json.backup
~~~

### 12.2 上传更新

上传新版本时覆盖代码文件，但保留：

- config.json
- log/
- .venv/（如果使用手动虚拟环境）

更新依赖：

~~~bash
sudo -u www /www/xiuxian_bot/.venv/bin/pip install -r /www/xiuxian_bot/requirements.txt
sudo chown -R www:www /www/xiuxian_bot
~~~

如果使用宝塔项目管理器环境，则在面板的依赖管理中重新安装 requirements.txt。

### 12.3 启动检查

重新启动项目后查看：

~~~bash
tail -n 100 /www/xiuxian_bot/log/xiuxian_bot.log
~~~

确认 Python 版本、NapCat 连接和群消息正常后，再关闭 debug。

## 13. 常见问题

### 13.1 面板提示 Python 版本不对

在项目配置中重新选择 Python 3.11.x，并在 SSH 中确认实际解释器：

~~~bash
/path/to/python3.11 --version
/www/xiuxian_bot/.venv/bin/python --version
~~~

如果两个版本不是 3.11.x，删除错误的虚拟环境后，用正确的 3.11.x 解释器重新创建。删除前先确认其中没有需要保留的配置文件。

### 13.2 项目启动后立即停止

检查：

- 启动文件是否为 /www/xiuxian_bot/run.py
- 工作目录是否为 /www/xiuxian_bot
- 运行用户是否有 config.json 和 log/ 的读写权限
- Python 是否为 3.11.x
- requirements.txt 是否安装到同一个解释器
- 配置 JSON 是否有效

命令行验证：

~~~bash
cd /www/xiuxian_bot
sudo -u www /www/xiuxian_bot/.venv/bin/python -m json.tool config.json >/dev/null
sudo -u www /www/xiuxian_bot/.venv/bin/python run.py
~~~

### 13.3 连接 NapCat 超时

确认：

- NapCat 配置的是正向 WebSocket，而不是反向 WebSocket
- ws_url 地址和端口正确
- 同机没有误写成其他服务器地址
- 分机没有误写 127.0.0.1
- token 完全一致
- 3001 端口被监听且安全组允许来源访问

### 13.4 已连接但收不到「小小」消息

确认：

- group_id 正确
- 挂机号仍在群内
- bot_qq 是「小小」的 QQ 号
- 「小小」的消息确实 @ 到挂机号
- 首次排查时 debug 为 true
- NapCat 登录号与 self_qq 对应

### 13.5 没有自动发送「挖灵石」

该监听要求：

- 消息 @ 到挂机号
- 若填写了 bot_qq，发送者必须是「小小」
- 文本同时包含“灵界离线储存还有”和“达到上限”

日志中应出现：

~~~text
收到灵界离线储存上限提醒，发送「挖灵石」
~~~

如果同时遇到表情验证码，先人工完成验证码，脚本会按现有流程暂停和恢复任务。

## 14. 宝塔上线检查清单

- [ ] Python 解释器确认是 3.11.x
- [ ] 没有使用系统默认 Python 或其他版本的 pip
- [ ] 项目目录为 /www/xiuxian_bot
- [ ] 启动文件为 run.py
- [ ] 项目运行用户为 www 或其他专用非 root 用户
- [ ] config.json 已填写且权限为 600
- [ ] ws_url、token、群号和 QQ 号已核对
- [ ] NapCat 已启用 OneBot v11 正向 WebSocket
- [ ] 同机 3001 没有对公网开放
- [ ] 宝塔项目或 Supervisor 只启用了一个实例
- [ ] 自动启动和自动重启已开启
- [ ] 已验证普通指令、验证码和「挖灵石」监听
- [ ] 服务器时区为 Asia/Shanghai
