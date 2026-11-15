# 宝塔面板部署 SnowLuma Web 教程

适用：Linux 服务器 + 宝塔面板（含「Python项目」管理器，企业版界面）。部署目标是**一个 Python 项目（Web+机器人同进程）+ 宝塔 MySQL 5.7 + 反向代理 HTTPS**。

> 端口提醒：`3306` 是 MySQL 端口，`8800` 是本项目 Web 端口，两者无关。公网只开放 80/443，8800 和 3306 都不要放行。

## 1. 前置安装（宝塔软件商店）

1. **Python 项目管理器**（你已安装，见添加项目界面）。
2. **MySQL 5.7**：软件商店搜索安装。已有 5.7+ 可跳过。
3. **Python 环境管理**：在 Python 项目管理器的「环境管理」中安装 **Python 3.11**。

## 2. 上传代码

```bash
mkdir -p /www/wwwroot
cd /www/wwwroot
# 方式一：git
git clone <你的仓库地址> snowluma-web
# 方式二：本地上传 zip 后解压到 /www/wwwroot/snowluma-web
```

确保目录里**没有** `.env`、`.venv`、`log/` 等本地产物（仓库本身不包含）。

## 3. 创建数据库

宝塔 → 数据库 → 添加数据库：

- 数据库名 `snowluma_web`，用户名/密码自定，字符集 **utf8mb4**。
- 本机 MySQL：`DB_HOST=127.0.0.1`、`DB_PORT=3306`。
- 独立云数据库：`DB_PORT=3306`，并在云数据库控制台把应用服务器 IP 加入白名单，宝塔防火墙**不放行** 3306。

## 4. 编写 .env

在 `/www/wwwroot/snowluma-web/.env` 创建（宝塔文件管理器直接新建即可）：

```ini
DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=snowluma_web
DB_USER=snowluma
DB_PASSWORD=你的数据库密码

# python -c "import secrets; print(secrets.token_urlsafe(48))"
APP_SECRET_KEY=换成随机长字符串

WEB_HOST=127.0.0.1
WEB_PORT=8800

ENVIRONMENT=production
TRUST_PROXY_HEADERS=1
```

- `APP_SECRET_KEY` 投产后不可更换（否则已加密的 token/AI key 无法解密，需重新录入）。
- `ENVIRONMENT=production` 时 Cookie 带 Secure，必须走 HTTPS（见第 7 步）。
- `TRUST_PROXY_HEADERS=1` 仅在反向代理后设置，让限速/审计记录真实客户端 IP。

全部环境变量一览（都有默认值或可选项，上面示例已覆盖必需项）：

| 变量 | 说明 |
|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | MySQL 连接（宝塔本机 3306） |
| `APP_SECRET_KEY` | ≥32 字符随机串，用于加密 secret |
| `WEB_HOST` / `WEB_PORT` | Web 监听地址/端口（默认 127.0.0.1:8800；无域名直连 IP 时改 `0.0.0.0`） |
| `ENVIRONMENT` | `development` 或 `production`（production 时 Cookie 带 Secure，必须 HTTPS） |
| `TRUST_PROXY_HEADERS` | 反向代理后设 `1`，仅信任 `X-Forwarded-For/Proto` |
| `DB_POOL_MIN` / `DB_POOL_MAX` / `DB_CONNECT_TIMEOUT` | 连接池（默认 1/10/10s） |
| `BOOTSTRAP_ADMIN_USERNAME` / `BOOTSTRAP_ADMIN_PASSWORD` | 一次性 bootstrap 初始管理员（可选，缺省交互输入） |

## 5. 面板添加 Python 项目（对应添加项目弹窗逐项填写）

| 弹窗字段 | 填写值 | 说明 |
|---|---|---|
| 项目名称 | `snowluma_web` | |
| Python环境 | `3.11` | |
| 启动方式 | **命令行启动** | FastAPI 属 ASGI；命令行模式最直观，不选 uwsgi/gunicorn |
| 项目路径 | `/www/wwwroot/snowluma-web` | |
| 启动命令 | 见下方 | |
| 环境变量 | **从文件加载** → `/www/wwwroot/snowluma-web/.env` | |
| 启动用户 | `www` | 需保证 www 对项目目录可写（日志写入 `项目目录/log/`） |
| 安装模块依赖包 | `/www/wwwroot/snowluma-web/requirements.txt` | 面板自动建 venv 并安装 |
| 项目初始化命令 | `python -m app.cli migrate` | 在创建 venv、装完依赖后执行；migrate 幂等可重复 |

**启动命令**（推荐用 `run.py`，它会自动读取项目目录的 `.env`，面板环境变量配置只作兜底）：

```bash
/www/wwwroot/snowluma-web/.venv/bin/python run.py
# 等价于：.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8800（此方式需面板「从文件加载 .env」）
```

注意：

- **不要**加 `--reload`、`--workers N`。本项目是单进程 asyncio 设计（机器人+调度+Web 同一事件循环），必须单实例。
- 启动时应用连接数据库并校验 migration，失败会拒绝启动，面板日志会显示具体原因。
- 权限：`chown -R www:www /www/wwwroot/snowluma-web` 并确保 `log/` 可写（`chmod -R u+rwX log` 或让面板以 www 创建）。

## 6. 创建管理员、导入旧配置（SSH 执行）

`run.py` 和 `app.cli` 都会自动读取项目目录的 `.env`，直接执行即可：

```bash
cd /www/wwwroot/snowluma-web
.venv/bin/python -m app.cli migrate      # 确保表已建（幂等）
.venv/bin/python -m app.cli bootstrap    # 创建初始管理员（交互输入用户名密码，无默认口令）
```

### 从旧版 snowluma 导入 JSON 配置（可选、显式执行）

```bash
.venv/bin/python -m app.cli import-json --config-dir /www/wwwroot/snowluma/config
```

- 仅当数据库尚无业务配置时导入；已有配置时拒绝，需 `--overwrite` 并交互确认（脚本部署可加 `--yes`）。
- 占位/示例 secret（如 `sk-你的...`）不导入，只报告跳过数量；绝不打印 secret 值，导入后到网页补录。
- 非法列表项逐条报告，不静默丢弃；不删除、不修改旧 JSON 文件。

### 导入前后的备份与回滚

1. 备份旧版 `config/` 目录（只读，导入不改写）。
2. 宝塔「数据库→备份」或 `mysqldump snowluma_web > backup_before_import.sql`。
3. 执行 `import-json`，核对输出的字段/记录计数与跳过警告。
4. 登录 Web 控制台核对连接与任务配置，补录被跳过的 secret。
5. 回滚：`mysql snowluma_web < backup_before_import.sql`（或 `--overwrite` 重新导入修正后的 JSON）。

## 7. 反向代理 + HTTPS

1. 宝塔 → 网站 → 添加站点（纯静态即可，PHP 版本选"纯静态"），绑定你的域名。
2. 站点设置 → **SSL** → Let's Encrypt 申请证书，开启「强制 HTTPS」。
3. 站点设置 → **反向代理** → 添加：目标 URL `http://127.0.0.1:8800`，发送域名 `$host`。
4. 检查反代配置文件包含以下头（宝塔默认模板一般已有，缺哪条补哪条）：

```nginx
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
```

`X-Forwarded-Proto` 必须有——应用依赖它识别 HTTPS。配置好后防火墙确认：**放行 80/443，不放行 8800**。

### 云端安全建议

- `ENVIRONMENT=production`，数据库仅对应用网段授权，3306 不对公网开放。
- Web 监听 `127.0.0.1`（无域名过渡期才临时改 `0.0.0.0` 并用 `development`），由反代终结 HTTPS。
- 生产 migration 由部署步骤显式执行，不要让多实例并发自动迁移（本项目本就是单实例设计）。
- 定期数据库备份（宝塔可设每日自动）；日志按日切割，保留天数由任务配置里的 `log_backup_days` 控制。
- 绑定域名 + HTTPS 后，把 `.env` 改回 `WEB_HOST=127.0.0.1`、`ENVIRONMENT=production`，并在安全组关闭 8800。

## 8. 首次启动与初始化机器人

1. 面板「Python项目」里**启动**项目，状态应为「运行中」，日志无报错。
2. 浏览器访问 `https://你的域名` → 登录页 → 用 bootstrap 的账号登录 → **强制修改临时密码**。
3. 「连接配置」页填写：WebSocket 地址（`ws://NapCat服务器:端口` 或 OneBot 服务地址）、access_token、群号、挂机号 → 保存。
4. 「运行控制」页 → 点击 **启动机器人**。

> 注意：**机器人不会随 Web 进程自动启动**。面板重启项目、服务器重启后，都需要登录网页在「运行控制」手动启动机器人（连接/任务状态会按旧版逻辑自动恢复）。

## 9. 日常运维

| 操作 | 方式 |
|---|---|
| 改配置/名单/开关 | 网页直接改，**保存即生效，无需重启**（见下节热重载说明） |
| 更新代码 | 覆盖代码文件 → 面板「重启」项目；重启为受控关闭，任务状态可恢复 |
| 执行 migration | SSH：`cd /www/wwwroot/snowluma-web && .venv/bin/python -m app.cli migrate`（自动读 .env），然后重启项目 |
| 看日志 | bot 日志：终端/面板日志 + `log/` 目录；Web 日志：仅 `log/web/` 子目录（不进终端），均按日切割 |
| 数据库备份 | 宝塔「数据库→备份」，建议每日自动备份 |
| 开机自启 | Python 项目设置中开启（MySQL 也要设为开机自启，且先于项目启动） |
| 忘记管理员密码 | `bootstrap --force` 追加新管理员，登录后停用旧号 |

日志分两路，互不混放，均每日 0 点切割：

- **bot 日志**：终端 + `log/` 目录（默认 `log/snowluma.log`，文件名可在任务配置页改），只含机器人业务内容，方便检索。
- **Web 日志**：仅 `log/web/` 子目录（`log/web/web.log`，切割为 `日期_web.log`），不进终端——HTTP 访问（含 `/api/status` 轮询）、数据库、Web 应用日志都在这里。

### 什么情况需要重启项目

- **不需要重启**：网页改配置/名单/开关——普通字段立即生效；连接字段（ws_url、token、群号、挂机号）触发受控重连；双修名单、自定义指令、验证码 provider 从数据库实时读取。
- **需要重启**（面板「重启」按钮，受控关闭、任务状态自动恢复）：更新代码、变更依赖、修改 `.env`、执行 migration 后。
- 机器人默认不随 Web 进程自动启动；如需开机/重启后自动拉起，在「任务配置」页勾选「**Web 启动时自动运行**」（`bot_auto_start`）——Web 服务启动时会自动启动机器人，连接配置不完整导致启动失败时只记录 Web 日志、不影响网页访问，可到「运行控制」手动重试。

## 10. 常见问题

- **启动失败：缺少环境变量 APP_SECRET_KEY** → `.env` 不在项目目录，或 `.env` 里没写该变量（`run.py`/CLI 均自动读项目目录 `.env`）。
- **启动失败：ModuleNotFoundError: No module named 'fastapi'** → 依赖没装进当前 venv：激活面板创建的 venv 后 `python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`。
- **启动失败：数据库不可用/schema 未就绪** → 先确认 MySQL 已启动、账号密码正确；SSH 手动跑一次 `python -m app.cli migrate` 看具体报错。
- **公网 IP 访问不了** → 依次检查：`.env` 的 `WEB_HOST` 是否 `0.0.0.0`（`ss -tlnp | grep 8800` 看监听地址）→ 宝塔防火墙放行 8800 → 云厂商**安全组**放行 8800（最常漏）。
- **页面能打开但登录后弹回登录页** → 没有 HTTPS 却设了 `ENVIRONMENT=production`（Secure Cookie 不走 HTTP）。过渡期改 `development`，绑定域名后改回。
- **页面能开但验证码/限速 IP 异常** → 反代缺 `X-Forwarded-For/Proto` 头，或 `TRUST_PROXY_HEADERS` 没设 1。
- **502** → 项目未运行或端口不对；面板日志和 `curl -I http://127.0.0.1:8800/login` 排查。
- **机器人连不上** → 网页总览看最近错误；检查 OneBot 服务地址、token、防火墙到 OneBot 主机的连通性；保存连接配置后触发受控重连。
- **忘记管理员密码** → 仅有一个管理员时：`python -m app.cli bootstrap --force` 追加新管理员，登录后在「用户管理」停用旧号。
