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

**启动命令**（面板创建完 venv 后路径一般为 `项目路径/xxx_venv/bin/python`，以面板实际生成的虚拟环境路径为准）：

```bash
/www/wwwroot/snowluma-web/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8800
```

注意：

- **不要**加 `--reload`、`--workers N`。本项目是单进程 asyncio 设计（机器人+调度+Web 同一事件循环），必须单实例。
- 启动时应用连接数据库并校验 migration，失败会拒绝启动，面板日志会显示具体原因。
- 权限：`chown -R www:www /www/wwwroot/snowluma-web` 并确保 `log/` 可写（`chmod -R u+rwX log` 或让面板以 www 创建）。

## 6. 创建管理员、导入旧配置（SSH 执行）

**重要**：CLI 不会自动读取 `.env`，先加载再执行：

```bash
cd /www/wwwroot/snowluma-web
set -a; source .env; set +a

# 1) 创建初始管理员（无默认口令，首次登录强制改密）
.venv/bin/python -m app.cli bootstrap

# 2) （可选）从旧版 snowluma 的 JSON 导入配置
.venv/bin/python -m app.cli import-json --config-dir /www/wwwroot/snowluma/config
```

- 数据库已有业务配置时 `import-json` 会拒绝；确认覆盖需加 `--overwrite`（交互输入 yes）。
- 导入不修改旧 JSON 文件；导入前建议用宝塔「数据库→备份」做一次快照。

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
| 执行 migration | SSH：`set -a; source .env; set +a; .venv/bin/python -m app.cli migrate`，然后重启项目 |
| 看日志 | 面板项目日志（uvicorn 输出）+ `/www/wwwroot/snowluma-web/log/`（按日切割） |
| 数据库备份 | 宝塔「数据库→备份」，建议每日自动备份 |
| 开机自启 | Python 项目设置中开启（MySQL 也要设为开机自启，且先于项目启动） |
| 忘记管理员密码 | `bootstrap --force` 追加新管理员，登录后停用旧号 |

## 10. 常见问题

- **启动失败：缺少环境变量** → 环境变量未选「从文件加载 .env」，或文件路径不对。
- **启动失败：数据库不可用/schema 未就绪** → 先确认 MySQL 已启动、账号密码正确；SSH 手动跑一次 `python -m app.cli migrate` 看具体报错。
- **页面能开但验证码/限速 IP 异常** → 反代缺 `X-Forwarded-For/Proto` 头，或 `TRUST_PROXY_HEADERS` 没设 1。
- **502** → 项目未运行或端口不对；面板日志和 `curl 127.0.0.1:8800/login` 排查。
- **机器人连不上** → 网页总览看最近错误；检查 OneBot 服务地址、token、防火墙到 NapCat 主机的连通性；保存连接配置后触发受控重连。
