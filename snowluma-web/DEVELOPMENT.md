# SnowLuma Web 版开发规范

本文档是 `snowluma-web/` 的开发约束和验收依据。目标是基于当前唯一维护的 `snowluma/` 版本，新增带网页登录和 MySQL 配置管理的版本。实现者必须先阅读本文档，再检查 `../snowluma/` 的代码；不得根据旧版 NapCat、README 的简写或个人猜测重写游戏业务。

## 1. 目标与范围

### 1.1 目标

- 保留当前 SnowLuma 版的机器人行为、消息解析、任务状态恢复、定时调度和 OneBot v11 正向 WebSocket 通信。
- 提供受账号保护的 Web 控制台，用于登录、查看运行状态、管理配置和执行明确允许的运行时操作。
- 将机器人业务配置和列表配置迁入 MySQL 5.7；应用部署密钥仍从环境变量或部署密钥文件读取。
- 新版本独立放在本目录。第一阶段不得修改或重构 `../snowluma/`、`../napcat/`，不得让新版导入旧版私有模块作为正式运行依赖。
- 此目录第一阶段只包含新版代码和开发文档。不要复制用户本地配置、日志、虚拟环境、缓存或运行状态。

### 1.2 不在范围内

- 不迁移或恢复 NapCat 版特有行为；NapCat 已废弃。
- 不改 OneBot 协议，不更换 SnowLuma 连接方式，不把游戏任务改成网页模拟操作。
- 不增加多机器人/多群租户隔离、消息队列、微服务或集群调度，除非另行批准需求。
- 不把 MySQL 用作日志文件、游戏聊天全文或验证码图片的存储。结构化审计记录可进 MySQL；运行日志继续写本地日志文件并按日切割。
- 不把数据库密码、OneBot token、AI API key 或密码明文写入 Git、前端资源、日志、异常响应或数据库配置表。

## 2. 迁移源与保护规则

唯一迁移源是 `../snowluma/`。重要入口和职责如下：

| 当前文件 | 当前职责 | 新版要求 |
|---|---|---|
| `../snowluma/run.py`、`../snowluma/app/__main__.py` | 进程启动入口 | 保留可预测的命令行入口；启动 Web 和机器人生命周期 |
| `../snowluma/app/main.py` | WebSocket 客户端、机器人初始化、启动流程和定时调度 | 先逐项梳理启动顺序、任务并发和取消逻辑，再迁移；Web 生命周期不能阻塞机器人 |
| `../snowluma/app/config.py` | 读取、校验主配置及三个附属 JSON 配置 | 拆分成配置模型、校验、数据库 repository；保留默认值和校验语义 |
| `../snowluma/app/snowluma.py` | OneBot WebSocket、重连、API echo 回执和限速 | 业务协议行为必须保持一致 |
| `../snowluma/app/parsers.py` | 游戏回复、状态、消息段解析 | 原样迁移解析语义；对照已有边界格式，不按表面文案简化 |
| `../snowluma/app/captcha.py` | 验证码 AI 识别、交叉判定和点击 | 保留多 provider、分歧判定、失败转人工及恢复逻辑 |
| `../snowluma/app/bot/` | 日常任务、秘境、宗门、市场、双修、药材等 | 以该目录所有 Mixin 和调用关系为准完整迁移 |
| `../snowluma/app/log_setup.py` | 日志初始化、日切和保留 | 保留日志能力；网页只能查询允许展示的运行状态/日志摘要，不可读取任意路径 |
| `../snowluma/config/ex_*.json` | 主配置、名单、自定义指令、验证码 AI 示例 | 作为字段及默认值映射来源，不是删减功能的依据 |

改造前必须制作“旧实现符号/调用点 -> 新实现位置”的迁移表。发现 README、示例模板、代码三者不一致时，以活跃版代码和任务状态逻辑为准，并在本文档末尾的迁移记录中标注判断依据；不能静默删字段或改变默认值。

## 3. 保持的机器人功能

以下均为迁移要求，不是可选功能。实现时逐项比对 `../snowluma/README.md` 的功能说明和 `../snowluma/app/bot/`。

### 3.1 启动、连接与恢复

- 配置校验通过后连接 SnowLuma 正向 WebSocket；支持 `ws://`、`wss://`、可选 access token、断线指数退避重连。
- 等待连接在线后读取登录信息；实际登录 QQ 与配置 `self_qq` 不一致时按旧版行为校正运行值，并记录日志。
- 连接稳定后启动后台通用指令循环，立即运行一次每日流程，然后进入调度。
- 主动 OneBot API 调用继续使用 echo 关联回执、超时处理、统一限速和串行操作保护。
- 悬赏令、秘境/秘域等待、结算和重启恢复必须保留旧版状态机。恢复后重查日常；只补未完成流程；全部完成且当前空闲后才恢复 `default_state`。
- 取消应用时，停止接收新工作、取消并等待后台任务、关闭 WebSocket 与数据库连接池；不得留下未 await 的任务。

### 3.2 日常和定时任务

- 启动时立即执行一次日常流程；`daily_hour` 每天再执行日常流程，默认 08:00。
- 每天 12:31 按 `realm_type` 自动探索：`秘境`、`秘域` 或 `null`（不自动探索）；秘境和秘域共享游戏每日次数。
- 每天 22:00 晚间查漏。
- `dual_time`（默认 07:30）执行双修调度；`dual_cultivation` 控制默认开关。
- 坊市监控开启时只在 09:00–24:00 巡查，每 8 分钟一次；保留开关和开启后立即巡查一轮的行为。
- 自定义指令按各自时间、次数、间隔执行；旧版每小时重载该配置。新版可采用数据库版本通知/短间隔轮询，但不能要求重启才读取列表变更，除非 UI 明确提示并获得用户确认。
- 每个定时任务异常按旧版策略最多重试 3 次、间隔 5 分钟；任务失败不能使主进程退出。
- 所有时间使用 `Asia/Shanghai` 作为业务时区，存储时间时明确时区语义；禁止依赖云主机未声明的本地时区。

### 3.3 任务业务清单

- 每日签到、宗门丹药领取、宗门任务优先级/冷却/剩余次数恢复。
- 悬赏令按成功率和修为奖励选择；支持活动结束提醒、超时结算及进程重启恢复。
- 秘境探索：解析剩余次数和已探索状态；检测剩余次数时补做；根据「道友已…：地点」一类结构判定进入；结束提醒按任务上下文分流。
- 秘域探索：解析按钮和地图；隐藏路线优先规则、禁区不选、高危最多 1 个、余位优先中危再低危、最多 3 处；按偏好选丹药，无有效偏好时使用旧版 fallback；选区中验证码通过后从头重试选区；完成出发、结算、重启恢复。
- 手动发送「探索秘域」后接管地图面板；保留配置开关、提示开关、发起者识别、面板过期判定和已有流程冲突保护。
- 双修名单逐个发送；自身次数耗尽停止，对方次数耗尽切换下一位；名单遍历结束停止。群聊管理员指令可运行时开启/关闭，行为与旧版一致。
- 游历感悟、被传功冷却和 `master_qq` 通知；运行时开关不持久化时重启默认行为必须与旧版定义一致。
- 灵田主动收取及成熟推送；离线储存接近上限时挖灵石结算。
- 坊市收藏物品巡查，发现装备/技能时通知管理员。
- `/药材` 流程：读取多页药材背包，逐个按平均价格上架，成功后等待 3 秒，每轮重新读取，失败不重试，执行中拒绝重复触发，验证码时暂停并恢复，最后通知结果。
- 验证码：配置启用多个视觉模型时并发识别；答案一致直接使用、仅一个成功时采用、答案分歧按置信度策略选取；AI 不可用或识别/点击失败时转人工通知；验证码期间阻止不安全的新指令并在通过后恢复中断任务。
- 所有被动事件、消息过滤（群号、挂机号、小小 QQ、@挂机号等）、管理员 QQ 指令权限均按旧版迁移。

## 4. 目标架构

推荐保持一个部署单元、一个 Python 进程和一个 asyncio 事件循环：Web API、页面、机器人客户端和调度器共享一个受控的 `BotRuntime`。不要让每个 Web 请求创建新的 bot/client，也不要让 Web 控制接口直接操作任意内部字段。

建议目录（可调整命名，不可混淆职责）：

```text
snowluma-web/
├── DEVELOPMENT.md
├── README.md
├── pyproject.toml 或 requirements.txt
├── migrations/                 # 版本化 SQL/Alembic migration
├── app/
│   ├── main.py                 # ASGI 工厂、lifespan、启动/关闭
│   ├── settings.py             # 环境变量/部署密钥，不含业务配置
│   ├── db/                      # engine、session、repository、migration helpers
│   ├── models/                  # ORM/校验模型
│   ├── auth/                    # 登录、会话、密码、权限依赖
│   ├── web/                     # 页面路由、API schema、模板/静态资源
│   ├── services/                # 配置服务、审计服务、runtime 控制服务
│   ├── runtime/                 # 生命周期、调度器、状态快照、bot facade
│   └── bot/                     # 从活跃 SnowLuma 迁移的业务代码
├── templates/
├── static/
└── tests/
```

### 4.1 运行时状态与配置分离

- 持久配置：保存在 MySQL，由配置服务读取和校验。
- 瞬时状态：当前连接状态、当前任务、验证码暂停状态、后台任务句柄等只属于当前 `BotRuntime`；不得误写成持久配置。
- Web 只能通过 `RuntimeControlService` 的显式方法操作，例如 `start_daily()`、`set_market_monitor(enabled)`、`reload_configuration()`、`get_status()`。
- 对执行中任务执行配置修改时，先定义字段的生效方式：安全的列表/开关可热加载；WebSocket URL、账号、连接 token 等连接字段需要受控重连或重启。不能让 bot 持有的 `cfg` 与数据库版本各自漂移。
- 配置变更采用“读取 -> schema 校验 -> 数据库事务提交 -> runtime 应用 -> 记录结果”的顺序。应用失败时返回明确状态，不能显示保存成功但后台仍使用旧值。
- 运行时手动开关与持久默认开关分别建模。例如市场监控页面需要清楚显示当前运行值和下次启动默认值；不改变旧版 `/开启监控` 等命令的持久化语义。

### 4.2 页面和接口

第一阶段必须有以下页面/能力：

1. 登录/退出、修改自己的密码。
2. 总览：机器人在线/离线、当前账号和群、最近连接状态、活动任务、验证码待处理状态、最近错误摘要。
3. 基础连接与群配置：WebSocket 地址、token（编辑时隐藏当前值）、群号、挂机号、小小 QQ、管理员 QQ、通知模式。
4. 任务配置：默认状态、秘境/秘域类型、每日时间、双修开关/时间、坊市监控、手动秘域接管选项、师父 QQ、发送/API/回复超时等。
5. 双修名单 CRUD；自定义指令 CRUD（时间、指令、次数、间隔、启用状态）；验证码 AI provider CRUD（名称、API key、base URL、模型、启用状态、超时、置信度）。API key 输入后仅返回是否已配置/脱敏尾部，不可再次返回明文。
6. 受控操作：启动/停止应用（仅设计成完整、可恢复的 runtime 生命周期操作）、运行每日流程、晚间查漏、秘境探索、开启/关闭坊市监控、双修和传功提醒。操作必须显示确认、互斥状态、执行中/成功/失败结果；不能重复并发启动同一任务。
7. 用户管理仅管理员可访问：创建账户、禁用账户、重置密码、指定角色、撤销会话。禁止公开注册和默认口令。
8. 审计记录：登录失败/成功、创建/禁用账户、配置变更（字段名和前后值；密钥值仅记为已变更，不记录内容）、手动任务操作、退出登录。

每个修改接口都必须经过身份认证、角色授权、输入校验和审计。访客不得访问页面 API 的数据接口；不能只在前端隐藏按钮。

## 5. Web 账号和安全要求

### 5.1 账户与角色

- 首版支持 `admin` 与 `viewer` 两种角色。`admin` 可看状态、修改配置、执行受控操作、管理用户；`viewer` 只能看状态和只读配置摘要，不能拿到密钥、修改配置、触发任务或管理账户。
- 禁止公开注册。初始管理员必须通过一次性 bootstrap CLI/命令创建，使用环境变量提供用户名和临时密码，或首次启动时交互式设置；不能在代码、示例文件或 migration 中放默认管理员密码。
- 管理员可创建其他账号、设定角色、禁用账号和发起密码重置。重置后用户必须设置新密码；新账户首次登录要求改掉临时密码。
- 用户名唯一且规范化（trim、长度限制、大小写规则固定）；禁用账户即时失效。

### 5.2 密码、会话和请求保护

- 使用成熟密码哈希库（Argon2id 优先，或经审查的 bcrypt）；每个密码独立随机 salt。禁止明文、可逆加密或快速 SHA 哈希存储密码。
- 会话使用随机不可预测的服务端 session id；首选 DB-backed session 表，以支持退出、过期、禁用用户后撤销全部会话。Cookie 设置 `HttpOnly`、`SameSite=Lax` 或更严格、生产 HTTPS 时 `Secure`；登录成功后轮换 session id。
- 有绝对过期和闲置过期时间，退出登录撤销服务端会话。所有写操作使用 CSRF token；同源校验不能作为唯一 CSRF 防护。
- 登录失败做账号/IP 维度限速和短暂锁定，错误信息不泄露用户名是否存在。密码重置/创建账户等高权限行为必须审计。
- 生产环境只接受 HTTPS；反向代理下仅信任明确配置的代理头。设置安全响应头，限制请求体大小。
- WebSocket 管理端点（若有）必须沿用相同会话认证与角色检查；不能因使用 WebSocket 绕过授权。
- 模板默认自动转义；API 错误不返回 trace、SQL、密钥或本地路径。访问日志不得写 Cookie、密码、token、API key。

## 6. MySQL 5.7 规范

### 6.1 连接参数

数据库服务地址/端口由部署环境配置；端口指 **MySQL 服务端口，不是 Web 页面端口**。

| 环境 | 默认连接例子 | 端口 |
|---|---|---:|
| 本地开发 | `127.0.0.1:3007` | `3007` |
| 云端部署 | 由云端 MySQL 主机地址配置 | `3306` |

通过环境变量提供连接信息，建议使用独立变量而不是把凭据提交进 DSN：`DB_HOST`、`DB_PORT`、`DB_NAME`、`DB_USER`、`DB_PASSWORD`、`DB_POOL_MIN`、`DB_POOL_MAX`、`DB_CONNECT_TIMEOUT`。本地 `.env` 必须加入 `.gitignore`；提供 `.env.example` 时只能放无密码示例。开发默认端口可设为 3007；部署文档必须明确云端用 3306，禁止把 3007 写死在代码中。

应用应在启动时连接数据库并检查 schema migration 版本；缺库、认证失败或 migration 未完成时清楚报错并停止启动，不能偷偷退回 JSON 配置或空配置运行。生产环境由部署步骤显式执行 migration；不要让多个应用实例同时自动跑 migration。

### 6.2 SQL 和兼容性

- DDL 和 ORM SQL 必须兼容 MySQL 5.7；不要使用 8.0 才有的语法/函数、窗口函数、`utf8mb4_0900_*` collation、原子 DDL 假设或 `CHECK` 约束（5.7 不可靠执行 CHECK）。
- 字符集使用 `utf8mb4`，选择 MySQL 5.7 支持的 collation（如 `utf8mb4_unicode_ci`，并明确用户名大小写规则）。表引擎使用 InnoDB。
- 每个表定义主键、必要索引、创建/更新时间；用 `DATETIME(3)` 或一致的 UTC datetime 方案，应用层统一时区转换。
- 参数化 SQL；事务只覆盖必要写操作；设置连接池回收、连接超时和健康检查；断线后按有限次数安全重试，不重复执行非幂等任务。
- 避免把整份配置塞进一个 JSON 大字段。MySQL 5.7 虽支持 JSON 类型，但主配置字段、列表和敏感字段应明确 schema，便于校验、迁移、审计和权限控制。
- 所有新表由可重复、版本化 migration 创建；升级有明确版本号。不要在应用启动时临时拼接建表 SQL。

### 6.3 最小建议表

实现者可以调整字段名，但必须保持语义、约束和唯一性：

| 表 | 最低字段/用途 |
|---|---|
| `schema_migrations` | migration 版本、执行时间；用于检查 schema 状态 |
| `app_users` | `id`、唯一 `username`、`password_hash`、`role`、`is_active`、`must_change_password`、失败计数/锁定时间、创建/更新时间、最近登录时间 |
| `web_sessions` | 随机 session id 的哈希、`user_id`、创建/闲置/绝对过期时间、撤销时间；索引 user/expiry |
| `bot_settings` | singleton 主配置记录；旧 `ex_config.json` 中的业务配置字段逐项映射，含版本号/更新时间/更新用户 |
| `dual_partners` | 排序、道号 `id`、次数 `count`、创建/更新时间；支持稳定排序和唯一规则 |
| `custom_commands` | 排序、`time`、`command`、`count`、`interval`、启用状态及更新时间 |
| `captcha_ai_providers` | 排序、名称、API key 密文、base URL、模型、启用状态；API key 不得明文保存，需应用密钥加密并支持轮换 |
| `captcha_ai_settings` | 总开关、timeout、confidence threshold、其他全局验证码参数 |
| `audit_logs` | 操作者、事件、目标、结果、时间、来源 IP；禁止记录密码、token、API key 明文 |
| `runtime_events`（可选） | 最近有限数量的连接/任务状态事件摘要；不是完整日志存储 |

如果采用 secret encryption，`APP_SECRET_KEY` 从独立环境/密钥服务提供，不存 MySQL；启动时校验密钥长度/格式。key 轮换要么有明确迁移工具，要么必须在文档说明需重新录入已有 provider key。

### 6.4 配置持久化语义

- 所有业务配置有数据库中可追踪的版本号。每次保存在事务中更新版本号和更新时间；冲突更新应返回 409 并要求页面重新加载，避免多人覆盖。
- 先完整校验配置（包括 URL scheme、必填项、QQ 数字、布尔值、时间格式、数值范围、realm 枚举、名单/指令结构），不合法时拒绝整次保存，不做部分静默丢弃。
- 配置页面展示旧 JSON 字段对应的值、默认值和用途。对于 `realm_type = null`、空 access token、空 `master_qq` 等旧语义必须区分“空/关闭”与默认值。
- secret 读取接口只返回 `configured: true/false` 和脱敏提示；更新时只接受新值或显式清除动作。日志/audit 仅存“secret changed/cleared”。
- 保存数据库配置和应用到 runtime 不是一个原子事务。记录应用状态；发生应用失败时显示“已保存但尚未生效”，提供重试应用/受控重启，不谎报成功。

## 7. 旧配置字段映射要求

逐项从 `../snowluma/config/ex_config.json`、`ex_dual_partners.json`、`ex_custom_commands.json`、`ex_captcha_ai.json` 和 `../snowluma/app/config.py` 映射到 MySQL schema。以下字段不能遗漏：

| 配置域 | 字段 |
|---|---|
| OneBot/群 | `ws_url`、`access_token`、`group_id`、`self_qq`、`bot_qq`、`admin_qq`、`captcha_notify_mode` |
| 任务默认/探索 | `default_state`、`realm_type`（允许 SQL NULL 对应 JSON null）、`manual_secret_realm`、`manual_secret_realm_notice` |
| 冷却/定时 | `master_qq`、`daily_hour`、`dual_cultivation`、`dual_time`、双修名单 |
| 运行行为 | `market_monitor`、自定义指令列表、`send_interval`、`api_timeout`、`reply_timeout` |
| 验证码 | `captcha_ai_enabled`、`captcha_click_action`、provider 列表、`timeout`、`confidence_threshold`，以及 provider `name`、`api_key`、`base_url`、`model` |
| 日志/调试 | `debug`、`log_file`、`log_backup_days` |
| 兼容默认值 | `reconnect_initial_seconds`、`reconnect_max_seconds` 和 `config.py` 内所有 `setdefault` 默认值 |

注意：模板未列出的 `captcha_ai_*` 兼容字段也可能由代码使用。迁移时对 `../snowluma/app/config.py` 做完整字段审计，不能只按模板建表。路径类/纯部署项（例如日志文件路径）可继续由环境变量管理，但 UI 若不提供设置，必须在文档解释边界，不得悄悄丢掉行为。

## 8. JSON 到 MySQL 的初始化导入

- 提供单独、显式、可重复运行的 CLI，例如 `python -m app.cli import-json --config-dir ...`；普通服务启动不自动导入。
- 导入前检查文件存在性、JSON 类型、字段校验和冲突策略；默认只在数据库尚无业务配置时导入，若已有配置必须拒绝覆盖，除非用户显式指定 `--overwrite` 并再次确认。
- 导入结果打印字段/记录计数和脱敏警告；绝不输出 token/API key 的值。
- 空白或模板示例 secret（如 `sk-你的...`）不得作为有效密钥导入；只导入实际配置值。
- 列表保持输入顺序；对非法单项不能默默跳过后仍报告全部成功，应返回错误项并让用户决定修正或跳过。
- 导入成功不删除、不重写旧 JSON 文件；迁移备份和回滚由部署者保留。文档需给出备份、导入、校验、切换、回滚步骤。

## 9. 执行顺序和阶段交付

实现者按阶段提交，不能一次把所有功能重写后才验证：

### 阶段 A：盘点与基线

- 记录活跃版功能/配置/调度/状态恢复清单；给出每项旧代码来源和新版目标位置。
- 确认 Python 版本和依赖策略；列出新增加的 Web、ORM、MySQL driver、session/password 库及版本约束。
- 复制/迁移业务代码前先确认当前工作树状态；只在 `snowluma-web/` 工作。

### 阶段 B：数据库与认证骨架

- 建 migration、MySQL 5.7 schema、环境变量设置、连接池和健康检查。
- 建管理员 bootstrap、登录/退出、session 撤销、权限依赖、CSRF、限速、账户管理与审计。
- 在数据库不可用、无 migration、管理员未初始化等情况下给出明确的启动行为。

### 阶段 C：配置读写和迁移工具

- 建配置模型、完整校验、repository、配置版本冲突处理和 secret 加密。
- 实现 JSON 导入 CLI；逐项对照字段映射表验证默认值、null、空值、列表排序和 secret 脱敏。
- 完成基础配置页、任务配置页、双修名单、自定义指令、验证码 provider 管理。

### 阶段 D：机器人迁移与生命周期

- 迁移 WebSocket 客户端、parsers、captcha、所有 bot mixin，并保留模块职责与调用顺序。
- 做 `BotRuntime` 单实例生命周期、定时器与 Web ASGI lifespan 集成；Web API 经 service facade 调用。
- 先完成连接/收消息/发 API 的回放验证，再迁移长任务恢复、日常、秘境、验证码等复杂流程。

### 阶段 E：控制台和受控操作

- 实现状态总览、运行操作、互斥和执行结果反馈、运行事件、审计展示。
- 验证 admin/viewer/匿名三种权限；验证网页保存后 runtime 刷新语义和失败状态。

### 阶段 F：部署文档与验收

- 提供本地和云端 `.env.example`、MySQL 5.7 建库授权 SQL、migration、管理员 bootstrap、启动/停止/备份/恢复/升级步骤。
- 本地示例数据库端口使用 3007；云端默认示例端口使用 3306。实际 `DB_HOST` 可不同，不能在代码写死。
- 部署文档说明 Web 监听端口与数据库端口是两回事，并明确反向代理/HTTPS/防火墙建议。
- 全部验收项通过后更新本文件的迁移记录和限制说明。

## 10. 验收清单

完成时逐项给出实际结果，不得用“已迁移”代替证据：

### 10.1 项目隔离

- [ ] `git diff` 确认改动仅在 `snowluma-web/`（必要时仅仓库根 `.gitignore`/总 README 的明确新增说明；未经要求不改旧业务代码）。
- [ ] 新版不 import `napcat`，不把 NapCat 行为作为依据；旧 `snowluma/` 可按原命令启动。
- [ ] 新目录不包含真实 `.env`、数据库密码、AI key、QQ 配置、日志、虚拟环境或运行数据。

### 10.2 数据库

- [ ] 在 MySQL 5.7 上从空数据库执行 migration 成功，并能重跑/识别已执行版本。
- [ ] 本地通过 3007 连接；云端配置用 3306；端口只由环境变量决定。
- [ ] 中文、唯一约束、事务、session 过期、连接断开和恢复均验证。
- [ ] 数据库不可用时服务明确失败，不使用 JSON/内存配置降级继续运行。
- [ ] 配置值、用户、名单、provider、审计记录在重启后保留；密码和 API key 不以明文存储。

### 10.3 账号权限

- [ ] 未登录无法读取任何配置/status API，也无法调用写操作。
- [ ] viewer 无法修改配置、取得 secret、管理用户或运行任务；手工构造 HTTP 请求仍被拒绝。
- [ ] 仅 bootstrap 创建首个管理员；公开注册不存在；禁用用户和退出后旧 session 失效。
- [ ] Cookie、CSRF、密码哈希、限速、审计与敏感信息脱敏符合第 5 节。

### 10.4 功能保持

- [ ] 逐项对照第 3 节，提交迁移矩阵，所有功能注明“迁移位置/验证方式/结果”。
- [ ] 验证器对日常清单格式变化、任务进行中重启、活动任务结算、验证码恢复、秘域选区规则和面板接管做有代表性的回放验证。
- [ ] 定时任务按 Asia/Shanghai 时间触发；重复触发、任务执行中手工启动和任务异常不会造成并发重复操作。
- [ ] 日志保留与敏感信息过滤验证；错误不会泄漏数据库连接串或秘密。

### 10.5 管理界面

- [ ] 所有配置字段有类型、范围、默认值、必填规则和保存失败提示。
- [ ] API key/token 仅允许写入或清除，读取始终脱敏。
- [ ] 并发修改出现版本冲突时不覆盖他人新配置。
- [ ] 受控任务有状态、互斥、防重复触发、失败反馈和审计记录。
- [ ] 桌面和窄屏页面可操作，表单校验和会话过期行为清楚。

## 11. 开发交付要求

交给主维护者审阅时，必须附上：

1. 实际目录结构和本地启动命令。
2. MySQL 5.7 建库/授权/migration 命令，以及本地 3007、云端 3306 的环境变量示例。
3. 管理员首次创建、登录、创建 viewer/admin、禁用和密码重置步骤。
4. JSON 导入和回滚流程，含导入字段/记录数摘要。
5. 完整的迁移矩阵和第 10 节逐项验收结果；未完成项必须明确列出，不能声称全部功能完成。
6. 所有新增依赖及用途；所有需要人工配置的密钥、反向代理、HTTPS、数据库权限说明。
7. 关键设计说明：配置热加载策略、重启策略、任务互斥策略、MySQL 5.7 兼容验证方式。

## 12. 迁移记录

实现者完成每个阶段后在此追加日期、阶段、变更摘要、验证结果、未完成项和兼容性说明。不要删除前序记录。

### 2026-11-15 阶段 A–F：SnowLuma Web 版首次完整实现

#### 阶段 A：盘点与基线（2026-11-15）

- 盘点 `../snowluma/` 全部入口：`main.py`（连接/调度）、`config.py`（字段与默认值）、`snowluma.py`（OneBot WS/echo/限速）、`parsers.py`、`captcha.py`、`bot/` 全部 Mixin、`log_setup.py`、`config/ex_*.json`。
- 依赖策略：Python 3.11 + fastapi/uvicorn/jinja2/python-multipart/SQLAlchemy 2.0/PyMySQL/cryptography（Fernet）/argon2-cffi（Argon2id）/websockets 17.1/openai 3.16.2（验证码 AI 客户端，与旧版一致）。
- 仅在 `snowluma-web/` 工作；`git status` 确认仓库改动只有新增未跟踪目录 `snowluma-web/`，旧版 `snowluma/`、`napcat/` 未修改。

#### 阶段 B：数据库与认证骨架（2026-11-15）

- `migrations/001_init.sql` 建 11 表：schema_migrations / app_users / web_sessions / bot_settings / bot_setting_values / dual_partners / custom_commands / captcha_ai_providers / captcha_ai_settings / audit_logs / runtime_events。MySQL 5.7 兼容：InnoDB、utf8mb4_unicode_ci、无 CHECK 约束、保留字 `interval` 加反引号。
- migration runner（`app/db/engine.py`）：版本化、幂等、可识别已执行版本；启动时 DB 不可用/migration 失败直接拒绝启动，不降级 JSON。
- 认证：Argon2id 密码；DB-backed 会话（token 仅存 SHA-256 哈希、绝对 12h/闲置 2h、登录轮换、登出/禁用/撤销即时失效）；CSRF（登录前 preauth cookie double-submit，登录后 session token，字段名 `csrf_token`）；账户级 5 次失败锁 10 分钟 + 进程内 IP 级 10 次/10 分钟；审计覆盖登录成败、用户管理、配置变更、任务操作。
- bootstrap CLI：无默认口令，已存在管理员时拒绝（`--force` 才允许追加）。
- 验证：空库执行 migration 全部 11 表创建成功；重跑识别已执行版本；bootstrap/登录/强制改密/限速实测通过（见阶段 F 汇总）。

#### 阶段 C：配置模型与迁移工具（2026-11-15）

- `app/services/config_schema.py`：27 个字段元数据（类型/默认值/范围/枚举/必填），`validate_full_config` 只校验出现的键，支持部分页面保存；区分“空/关闭”（`realm_type` NULL、空 `master_qq`）与默认值。
- `app/services/config_service.py`：singleton 主配置 + 字段表存储（避免单 JSON 大字段）；版本乐观锁，冲突返回明确错误（页面提示刷新，不覆盖他人修改）；secret 空值=保留、`__CLEAR__`=清除；双修/指令/验证码 provider CRUD。
- secret 加密：`APP_SECRET_KEY` SHA-256 派生 Fernet key 加密 access_token 与 AI api_key；读取只返回 `configured`/脱敏尾值；audit 只记 changed/cleared。
- `app/cli.py import-json`：显式执行；已有业务配置拒绝导入（`--overwrite`+确认）；占位 secret（`sk-你的...` 等）跳过并计数；null/空必填项跳过保留默认；非法列表项逐条报告；不修改旧 JSON。
- 验证：从 `../snowluma/config/ex_*.json` 实际导入 25 个主配置字段、2 条双修名单、2 条自定义指令，跳过 3 个占位 secret；二次导入被正确拒绝；非法值（daily_hour=99）整次保存被拒。

#### 阶段 D：机器人迁移与生命周期（2026-11-15）

- 原样迁移：`snowluma.py`（WS/重连/echo/限速）、`parsers.py`、`log_setup.py`（路径自算）。适配迁移：`bot/` 全部 Mixin——`base.py` 增加 `get_dual_partners/get_custom_commands/update_injected_config/wait_custom_wake`（DB 注入点）；`dual.py/custom.py` 改读注入数据；`captcha.py` 改从 cfg 读 providers（原 `_load_providers` 语义保留）。
- `app/runtime/runtime.py` `BotRuntime`：单实例生命周期（连接→登录号校正→稳定 5s→自定义指令循环→立即每日流程→调度）；调度器 Asia/Shanghai naive 时间（`daily_hour`、12:31 秘境/秘域、22:00 查漏、`dual_time`）；任务异常重试 3 次/间隔 5 分钟；`_run_op` 互斥注册表防重复触发；`apply_config` 热加载字段直接生效、连接字段（`ws_url`/`access_token`/`group_id`/`self_qq`）受控重连；`get_status` 快照 + 最近错误捕获。
- Web 经 `RuntimeControlService` facade 操作，不直接触碰 bot 内部字段。
- 验证：21 个模块全部导入成功；BotRuntime 14 个关键方法签名核对通过；旧版 `SnowLumaBot` 25 个公开方法在新版**无缺失**（新版新增恰为 4 个 DB 注入方法）。真实 OneBot 连网回放未执行（见未完成项）。

#### 阶段 E：控制台与受控操作（2026-11-15）

- 页面：登录/退出/改密、总览（30s 自动刷新 + `/api/status`）、连接配置、任务配置、名单管理（双修/指令/验证码 provider）、受控操作、用户管理、审计。
- 受控操作：start/stop-bot、daily、nightly、explore、herb、market-on/off、dual-on/off、beichuangong-on/off、reload-config；互斥防重复、执行结果反馈、审计记录。
- 验证（HTTP 级 E2E，本地 uvicorn + MySQL）：
  - E2E 14 项全部 PASS：登录页 200、错误密码 401、登录 303、强制改密跳转、dashboard、各配置页、未登录访问拦截（303→/login）、无 CSRF 写请求拒绝（403）。
  - 功能测试 16 项全部 PASS：配置保存（v1→版本递增）、版本冲突提示刷新、非法值拒绝、access_token 保存后脱敏显示 `supe****c123`、双修名单保存（2 项）、viewer 创建、强制改密 303→/password、改密 303→msg、viewer 可见 dashboard、viewer 导航隐藏管理入口、viewer 访问 `/settings/connection`、`/users` 被 303→/login、viewer 手工构造写请求被拒。
  - admin/viewer/匿名三种权限实测；保存后 runtime 刷新语义（未运行提示“启动时生效”，运行中热加载/重连分支）代码审查确认。

#### 阶段 F：部署文档与验收（2026-11-15）

- `README.md`：安装、MySQL 5.7 建库授权 SQL、`.env` 说明（本地 3007/云端 3306）、migration/bootstrap/启动、JSON 导入与回滚、页面与权限表、配置生效语义、反代/HTTPS/防火墙建议、常见问题。
- `.env.example`：无真实密码；明确 Web 端口与 DB 端口是两回事。
- `.gitignore` 确认忽略 `.env`、`.venv/`；仓库无真实密钥/QQ 配置/日志/运行数据。

#### 迁移矩阵（§3 功能 → 新版位置 / 验证方式）

| 旧功能（来源） | 新版位置 | 验证方式 | 结果 |
|---|---|---|---|
| OneBot 正向 WS、断线指数退避、echo 回执、统一限速（`snowluma.py`） | `app/snowluma.py`（原样迁移） | 导入验证 + 签名核对 | 通过* |
| 消息/状态/回复解析（`parsers.py`） | `app/parsers.py`（原样迁移） | 导入验证 | 通过 |
| 验证码 AI 多 provider 交叉判定、失败转人工（`captcha.py`） | `app/captcha.py` + `captcha_ai_providers` 表 | 导入验证 + provider CRUD 页面 | 通过* |
| 启动顺序、登录号校正、立即每日流程（`main.py`） | `app/runtime/runtime.py` `start/_post_connect_flow` | 代码审查 + 导入验证 | 通过* |
| 定时调度（daily_hour/12:31/22:00/dual_time，Asia/Shanghai） | `BotRuntime._scheduler_loop` | 代码审查 + 时区模块 `app/tz.py` | 通过* |
| 任务重试 3 次/5 分钟、失败不退出 | `BotRuntime.run_with_retries` | 方法签名核对 | 通过* |
| 自定义指令循环与配置热更新 | `bot/custom.py` + `wait_custom_wake` + DB 版本唤醒 | 导入验证 + 保存审计 | 通过* |
| 每日/宗门/悬赏/秘境/秘域/双修/坊市/药材/游历/传功 Mixin | `app/bot/*.py` | 旧版 25 公开方法逐一对照，无缺失 | 通过* |
| 状态恢复（悬赏/秘域重启恢复、default_state） | `bot/base.py` `recover/_restore_default_state_if_complete` | 代码审查 | 通过* |
| 手动“探索秘域”面板接管 | `bot/realm.py`（迁移保留） | 代码审查 | 通过* |
| 群聊管理员运行时开关（监控/双修等） | `bot/market.py`/`dual.py` + Web 运行值/默认值分离建模 | 代码审查 | 通过* |
| 主配置/名单/指令/验证码 AI 配置（`ex_*.json`） | `bot_settings`/`bot_setting_values`/`dual_partners`/`custom_commands`/`captcha_ai_*` 表 | import-json 实测 + 页面保存实测 | 通过 |
| 日志日切与保留（`log_setup.py`） | `app/log_setup.py` | 导入验证 | 通过 |

\* 标注项为静态/HTTP 级验证通过；真实游戏环境的连网行为回放见“未完成项”。

#### 验收清单结果（§10）

- 10.1 项目隔离：`git status` 仅新增 `snowluma-web/`；不 import napcat；`.env`/`.venv` 已忽略。✔
- 10.2 数据库：空库 migration 成功且幂等；本地 3007 实测；DB 不可用拒绝启动（lifespan 检查）；重启后配置/用户/名单/审计保留（func_test 多轮重启服务验证）；密码 Argon2id、AI key Fernet 密文。✔
- 10.3 账号权限：匿名全部 303→/login；viewer 写/管理页全拒（含手工构造请求）；仅 bootstrap 建号；禁用/登出撤销会话（revoke 实现+审计）。✔
- 10.4 功能保持：见迁移矩阵；定时任务 Asia/Shanghai（`app/tz.py` 统一 now）；`_run_op` 互斥防并发重复。有代表性回放验证未执行（见未完成项）。
- 10.5 管理界面：字段类型/范围/默认值/必填校验 + 保存失败提示实测；secret 只写/清除、读取脱敏实测；版本冲突不覆盖实测；受控操作互斥/审计实测。

#### 未完成项与限制说明

1. **真实 OneBot 连网回放未执行**（开发环境无 SnowLuma/游戏服务）：连接、收发消息、验证码识别点击、悬赏/秘域长任务恢复等运行时行为仅经静态验证（模块导入、方法对照、代码审查）。上线前建议：先以测试QQ 小号连接真实环境灰度，观察首个完整日程（08:00 日常、12:31 秘域、22:00 查漏、`dual_time` 双修）后再切正式账号。
2. `tests/` 目录未建立——验证脚本为临时 HTTP 测试（本地 E2E 14 项 + 功能 16 项，脚本在开发临时目录，未纳入仓库）。如需回归测试可后续补充 pytest 化。
3. IP 限速计数为进程内存态，多实例部署时不共享（首版单实例部署单元，符合 §4 约束）。
4. `runtime_events` 仅保留有限条数摘要，非完整日志存储（符合 §1.2 边界）。
5. MySQL 端口 3007 仅存在于 `.env.example` 本地示例，代码中无写死端口（`settings.py` 默认 3306）。

#### 兼容性说明

- 旧版 `../snowluma/` 未做任何修改，可按原命令独立启动；两版若共用同一 OneBot 服务，注意不要让同一 QQ 账号同时在线。
- JSON → MySQL 单向导入，导入不改写旧 JSON；回滚靠数据库备份（步骤见 README §6）。
- 旧版 `config.py` 的全部 `setdefault` 默认值已并入 `config_schema.py` 字段默认值，逐项对照未发现静默删字段；`realm_type` NULL 语义、空 `master_qq`、空 access token 均保留“空/关闭”与默认值的区分。
