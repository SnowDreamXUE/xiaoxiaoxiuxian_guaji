# SnowLuma Web

基于活跃版 [snowluma](../snowluma/)（NapCat 无关的修仙群机器人）的 Web 管理版本：机器人业务行为保持不变，业务配置从 JSON 迁入 MySQL 5.7，新增带账号登录的网页控制台。

- 机器人：OneBot v11 正向 WebSocket、消息解析、每日/秘境/悬赏/双修/坊市/药材/验证码 AI 等全部任务状态机与调度（业务时区 Asia/Shanghai）。
- Web 控制台：登录/会话/CSRF、admin 与 viewer 角色、审计日志、配置版本化保存（乐观锁）、受控运行操作。
- 敏感配置（OneBot access_token、验证码 AI api_key）使用 `APP_SECRET_KEY` 派生的 Fernet 加密存储，页面只显示脱敏值。

## 目录结构

```text
snowluma-web/
├── DEVELOPMENT.md        # 开发规范与迁移记录
├── requirements.txt
├── run.py                # 启动入口（python run.py）
├── migrations/001_init.sql
├── .env.example          # 环境变量示例（复制为 .env，不要提交）
├── app/
│   ├── main.py           # ASGI 工厂、lifespan
│   ├── settings.py       # 部署环境变量（不含业务配置）
│   ├── cli.py            # migrate / bootstrap / import-json
│   ├── db/               # engine、migration runner
│   ├── models/orm.py
│   ├── auth/             # Argon2id 密码、DB 会话、审计
│   ├── services/         # 配置 schema/服务、runtime 控制 facade
│   ├── runtime/          # BotRuntime 生命周期、调度
│   ├── bot/              # 迁移的业务 Mixin（与旧版职责一致）
│   └── web/              # 页面路由、权限/CSRF 依赖
├── templates/
└── static/
```

## 1. 环境要求

- Python 3.11+
- MySQL 5.7（InnoDB、utf8mb4_unicode_ci）
- 机器人需要可达的 SnowLuma OneBot 正向 WebSocket 服务

## 2. 安装

```powershell
cd snowluma-web
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## 3. 数据库准备（MySQL 5.7）

用 root（或管理员账号）执行一次建库授权，**端口是 MySQL 服务端口：本地开发示例 3007，云端一般 3306，以实际主机为准**：

```sql
CREATE DATABASE snowluma_web
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;
CREATE USER 'snowluma'@'%' IDENTIFIED BY '你的数据库密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, INDEX, ALTER
  ON snowluma_web.* TO 'snowluma'@'%';
FLUSH PRIVILEGES;
```

## 4. 环境变量

复制 `.env.example` 为 `.env` 并填写：

| 变量 | 说明 |
|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | MySQL 连接（本地 3007 / 云端 3306） |
| `APP_SECRET_KEY` | ≥32 字符随机串，用于加密 secret；`python -c "import secrets; print(secrets.token_urlsafe(48))"` 生成 |
| `WEB_HOST` / `WEB_PORT` | Web 监听地址/端口（默认 127.0.0.1:8800）。注意这是**页面端口**，与 MySQL 端口无关 |
| `ENVIRONMENT` | `development` 或 `production`（production 时 Cookie 带 Secure，应经 HTTPS 反代） |
| `TRUST_PROXY_HEADERS` | 反向代理后设为 `1`，仅信任 `X-Forwarded-For/Proto` |
| `DB_POOL_MIN/MAX`、`DB_CONNECT_TIMEOUT` | 连接池（默认 1/10/10s） |
| `BOOTSTRAP_ADMIN_USERNAME/PASSWORD` | 一次性 bootstrap 初始管理员（可选，缺省交互输入） |

**重要**：`APP_SECRET_KEY` 一旦投入使用不可更换，否则已加密的 access_token / AI key 将无法解密（需在页面重新录入）。

## 5. 初始化与启动

```powershell
# 1) 执行 migration（幂等，可重复运行）
.venv\Scripts\python -m app.cli migrate

# 2) 创建初始管理员（无默认口令；首次登录强制改密）
.venv\Scripts\python -m app.cli bootstrap

# 3) 启动
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8800 --env-file .env
# 或
.venv\Scripts\python run.py
```

启动时应用会连接数据库并校验 migration 版本；数据库不可用或 schema 不满足时**拒绝启动**，不会退回 JSON 配置运行。

## 6. 从旧版 JSON 导入配置（可选、显式执行）

```powershell
.venv\Scripts\python -m app.cli import-json --config-dir ../snowluma/config
```

- 仅当数据库尚无业务配置时导入；已有配置时拒绝，需 `--overwrite` 并确认（脚本部署可加 `--yes`）。
- 占位/示例 secret（如 `sk-你的...`）不导入，只报告跳过数量；绝不打印 secret 值。
- 非法列表项逐条报告，不静默丢弃。
- **不删除、不修改旧 JSON 文件**；导入前后建议做数据库备份。

### 迁移 / 回滚流程

1. 备份旧版 `config/` 目录（只读，导入不改写）。
2. `mysqldump snowluma_web > backup_before_import.sql`。
3. 执行 `import-json`，核对输出的字段/记录计数与脱敏警告。
4. 登录 Web 控制台核对连接与任务配置，补录被跳过的 secret。
5. 回滚：`mysql snowluma_web < backup_before_import.sql`（或 `--overwrite` 重新导入修正后的 JSON）。

## 7. Web 控制台

| 页面 | 说明 | 权限 |
|---|---|---|
| `/login` | 登录（失败限速：账户 5 次锁 10 分钟、IP 10 次/10 分钟） | 公开 |
| `/` | 总览：在线状态、当前账号/群、活动任务、验证码待处理、最近错误 | admin / viewer |
| `/settings/connection` | WebSocket 地址、token（只写/清除，读取脱敏）、群号、挂机号等 | admin |
| `/settings/tasks` | 每日/双修/秘域/坊市/超时等任务配置 | admin |
| `/settings/lists` | 双修名单、自定义指令、验证码 AI provider/全局设置 | admin |
| `/operations` | 启动/停止机器人、每日流程、查漏、秘境、坊市/双修/传功开关、重载配置 | admin |
| `/users` | 用户管理（创建/禁用/角色/重置密码/撤销会话） | admin |
| `/audit` | 审计日志 | admin |
| `/password` | 修改自己的密码（首次登录强制） | 登录用户 |

安全机制：Argon2id 密码哈希；DB-backed 会话（SHA-256 哈希存储、绝对 12h/闲置 2h、登录轮换、登出/禁用即撤销）；全部写操作 CSRF 保护；配置保存带版本乐观锁（冲突提示刷新，不覆盖他人修改）；审计不记录任何 secret 明文。

### 配置生效语义

- 保存配置先入库校验并提交版本，再应用到运行中的机器人；应用结果在页面明确反馈。
- 热加载字段（发送间隔、超时、开关等）立即生效；连接字段（`ws_url`、`access_token`、`group_id`、`self_qq`）变更触发受控重连。
- 运行开关（如坊市监控运行值）与持久默认值分开显示；不改变旧版群聊指令的持久化语义。

## 8. 部署建议（云端）

- `ENVIRONMENT=production`，`DB_PORT=3306`（按实际 MySQL 主机），数据库仅对应用网段授权。
- Web 监听 `127.0.0.1`，由 Nginx/Caddy 反代并终结 HTTPS；`TRUST_PROXY_HEADERS=1`。不要把 8800 直接暴露公网。
- 防火墙：放行 Web 反代端口与 MySQL（仅内网）；MySQL 端口不对公网开放。
- 生产 migration 由部署步骤显式执行（`python -m app.cli migrate`），不要让多实例并发自动迁移。
- 定期 `mysqldump` 备份 `snowluma_web`；日志文件按日切割保留（`log_backup_days`）。

## 9. 常见问题

- **启动报“缺少环境变量 APP_SECRET_KEY”**：未加载 `.env`。用 `--env-file .env` 或部署工具注入。
- **migration 报错/拒绝启动**：检查数据库连通性、账号权限与 MySQL 版本（需 5.7+，utf8mb4）。
- **忘记管理员密码**：由另一管理员重置；仅有一个管理员时可用 `python -m app.cli bootstrap --force` 创建新管理员。
- **机器人连不上**：在“连接配置”检查 `ws_url`/`access_token`/群号，保存后触发受控重连；连接事件见总览页运行事件。

## 10. 与旧版的关系

- 唯一迁移源是 `../snowluma/`；本目录可独立运行，不 import 旧版代码。
- 旧版 `snowluma/` 保持原样、可按原命令启动；两版共用 OneBot 服务时注意不要同时在线同一账号。
- 详细迁移矩阵与各阶段验证记录见 [DEVELOPMENT.md](DEVELOPMENT.md) 第 12 节。
