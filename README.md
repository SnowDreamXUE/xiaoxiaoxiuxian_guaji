# 小小修仙挂机机器人（已归档）

> **⚠️ 本项目已停止维护并归档。** 后续开发已迁移至基于 llbot 框架的新仓库：[SnowDreamXUE/xiuxian-llbot](https://github.com/SnowDreamXUE/xiuxian-llbot)（Web 版本），新功能、问题修复和支持请前往新仓库。本仓库代码仅作历史参考，不再接受更新。

QQ 群聊游戏「小小修仙」的自动挂机机器人项目。

项目采用纯规则驱动，不依赖 LLM：接收游戏机器人「小小」的回复，解析任务状态，并按照状态自动完成每日任务。NapCat 与 SnowLuma 两个版本曾共享同一套业务目标；NapCat 版因无头协议的官方风控风险已废弃，SnowLuma Web 版曾是主维护版本（业务代码迁移自 SnowLuma 版），现已迁移至 [xiuxian-llbot](https://github.com/SnowDreamXUE/xiuxian-llbot) 并改用 llbot 框架。

## 版本说明

| 版本 | 适用环境 | 连接方式 | 说明 |
|---|---|---|---|
| [xiuxian-llbot](https://github.com/SnowDreamXUE/xiuxian-llbot) | llbot 框架环境 | llbot 框架接入 | **推荐**，Web 版的后续维护版本，请前往新仓库使用 |
| [SnowLuma Web 版](snowluma-web/README.md)（已归档） | 宝塔面板 / 云服务器 / 本地 | OneBot v11 正向 WebSocket | 网页控制台 + MySQL 配置管理，已停止维护，由 xiuxian-llbot 接替 |
| [SnowLuma 版](snowluma/README.md)（已归档） | SnowLuma 所在 VMware 虚拟机 | OneBot v11 正向 WebSocket | 命令行经典版，功能一致，配置为本地 JSON，仅作历史参考 |
| [NapCat 版](napcat/README.md)（已废弃） | NapCat 所在主机或云服务器 | OneBot v11 正向 WebSocket | NapCat 使用无头协议，易被官方检测风控；已停止更新，仅作历史参考 |

SnowLuma Web 版曾是推荐的维护版本：机器人业务行为与 SnowLuma 版完全一致（签到、宗门丹药、宗门任务、悬赏令、秘境探索、双修、游历感悟、灵田收取、晚间查漏、验证码处理、坊市监控和药材自动上架，支持 `default_state` 重启恢复），在此之上增加了带账号登录的网页控制台、MySQL 5.7 配置管理、敏感信息加密、配置版本冲突保护和审计日志。随着 SnowLuma 停止维护，该项目已迁移至 [xiuxian-llbot](https://github.com/SnowDreamXUE/xiuxian-llbot) 并基于 llbot 框架继续开发，本仓库不再更新。本仓库内各版本的实际连接地址、消息格式和部署步骤请以对应版本 README 为准，仅作历史参考。

## 主要功能

- **状态驱动的每日流程**：启动时和定时任务执行前查询「日常」，只补做未完成项目；普通流程直接使用首次查询结果，不重复发送「日常」。
- **长任务恢复**：悬赏令、秘境探索等任务支持结束提醒、超时结算和重启恢复；秘境进入按「道友已…：地点」结构判定、结束提醒按任务上下文分流，标题文案变化（如「妖域通牒」）不影响识别；结算后重新查询「日常」，完成且空闲时恢复 `default_state`。
- **验证码转人工**：检测到表情验证码后通知管理员，并在验证期间暂停新指令。
- **被动事件处理**：响应灵田成熟、灵界离线储存接近上限等游戏推送。
- **坊市巡查**：根据游戏内收藏物品检查装备和技能，并按轮次通知管理员。
- **药材自动上架**：管理员发送 `/药材` 触发，自动解析药材背包并按平均价格逐个上架坊市，多页自动循环，完成后通知结果。
- **连接可靠性**：WebSocket 断线自动重连，OneBot API 使用 `echo` 匹配回执，主动指令统一限速。
- **独立运行**：两个版本各自使用虚拟环境、配置和日志目录，互不覆盖运行状态。

## 仓库结构

```text
xiuxian/
├── README.md                 # 项目总览和版本选择
├── snowluma-web/             # SnowLuma Web 版（推荐）
│   ├── README.md             # 安装、初始化、页面与权限说明
│   ├── DEPLOY_BAOTA.md       # 宝塔面板部署教程
│   ├── requirements.txt
│   ├── migrations/           # MySQL 结构迁移脚本
│   ├── run.py
│   ├── templates/ static/
│   └── app/                  # Web 控制台 + 机器人业务（bot/ 迁移自 snowluma）
├── napcat/                   # NapCat 版本（已废弃，仅历史参考）
│   ├── README.md             # NapCat 部署、配置和故障排查
│   ├── run.py
│   ├── config.example.json
│   ├── requirements.txt
│   └── app/
└── snowluma/                 # SnowLuma 命令行版本
    ├── README.md             # SnowLuma/VMware 部署、配置和故障排查
    ├── run.py
    ├── config/               # 配置文件统一存放（ex_*.json 为模板）
    ├── requirements.txt
    └── app/
```

SnowLuma 与 NapCat 两个命令行版本的代码结构保持相近：`config.py` 负责配置，`parsers.py` 负责消息解析，`bot.py` 负责业务流程，`main.py` 负责启动和调度；底层 WebSocket 客户端分别位于 `napcat.py` 和 `snowluma.py`。SnowLuma Web 版在此基础上拆分为 `app/web/`（控制台）、`app/runtime/`（生命周期与调度）、`app/bot/`（业务 Mixin）和 `app/services/`（配置服务），配置存入 MySQL。

## 快速开始

### SnowLuma Web 版（推荐）

```powershell
cd snowluma-web
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
# 编辑 .env，填写 MySQL 连接和 APP_SECRET_KEY
.venv\Scripts\python -m app.cli migrate      # 建表（幂等）
.venv\Scripts\python -m app.cli bootstrap    # 创建初始管理员
.venv\Scripts\python run.py                  # 启动，浏览器访问 http://127.0.0.1:8800
```

登录网页后在「连接配置」填写 WebSocket 地址、群号等，再到「运行控制」启动机器人。云服务器/宝塔面板部署见 [DEPLOY_BAOTA.md](snowluma-web/DEPLOY_BAOTA.md)，完整说明见 [snowluma-web/README.md](snowluma-web/README.md)。

### SnowLuma 版

```powershell
cd snowluma
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item config\ex_config.json config\config.json
# 编辑 config\config.json，填写虚拟机 WebSocket 地址和账号信息
.venv\Scripts\python run.py
```

详细说明见 [snowluma/README.md](snowluma/README.md)。SnowLuma 运行前还需要确认 VMware 网络、端口映射和虚拟机防火墙允许主机访问正向 WebSocket 服务。

## 配置和安全

- **SnowLuma Web 版**：部署配置在 `.env`（数据库连接、`APP_SECRET_KEY` 等，已忽略不提交）；业务配置（WebSocket 地址、群号、任务开关、双修名单、验证码 AI 等）存入 MySQL，登录网页控制台修改，access_token 和 AI key 加密存储、页面只显示脱敏值。
- **SnowLuma 版**：配置统一存放在 `snowluma/config/` 文件夹，模板为 `ex_config.json`，复制后生成同目录的 `config.json`，再填写群号、挂机号、游戏机器人 QQ、管理员 QQ 和 WebSocket 地址；NapCat 版仍为目录下的 `config.example.json`。
- 配置文件和 `.env` 可能包含群号、QQ 号和访问令牌，不要提交到 Git；项目 `.gitignore` 已忽略 `config.json`、`.env`、`.venv/`、日志和运行时缓存。
- `access_token` 未配置时可以留空；服务端配置了 token 时，客户端必须填写相同 token。
- Web 版 `group_id` 和 `self_qq` 是启动机器人的必填项（缺省时网页会拒绝启动）；命令行版 `bot_qq`、`admin_qq` 建议填写，以减少误收消息并确保通知可达。
- 各版本不要共用虚拟环境或配置；SnowLuma 与 SnowLuma Web 不要同时让同一 QQ 账号在线。

## 运行与日志

脚本启动后会：

1. 加载并校验配置。
2. 连接对应的 OneBot 正向 WebSocket。
3. 获取当前登录号并校正挂机号配置。
4. 立即执行一次每日流程。
5. 按配置执行每日流程、秘境探索、晚间查漏和坊市监控。

日志默认位于对应版本目录的 `log/` 下，按天切割并按配置保留历史日志。出现连接或任务问题时，先查看对应版本日志，再根据版本 README 的故障排查表处理。

## 开发和维护

**SnowLuma Web 版**：

- 业务配置字段与校验：`app/services/config_schema.py`。
- 页面与权限：`app/web/routes_pages.py`、`app/web/deps.py`。
- 机器人生命周期与调度：`app/runtime/runtime.py`；任务流程在 `app/bot/` 各 Mixin。
- 消息解析：`app/parsers.py`；数据库结构变更在 `migrations/` 新增版本化 SQL。

**命令行版本（SnowLuma / NapCat）**：

- 新增或修改任务解析：编辑对应版本的 `app/parsers.py`。
- 修改任务流程、验证码和坊市逻辑：编辑对应版本的 `app/bot.py`。
- 修改定时任务：编辑对应版本的 `app/main.py`。
- 修改 WebSocket 连接、重连、限速或 API 回执：编辑对应版本的底层客户端。

修改后建议先运行 `python -m compileall -q app`，再使用真实或离线消息进行回放测试。注意：本仓库已归档，后续开发请在 [xiuxian-llbot](https://github.com/SnowDreamXUE/xiuxian-llbot) 仓库进行；以下说明仅适用于本仓库内各版本的历史代码结构。

## 免责声明

- 本项目仅供个人学习与技术交流使用，禁止用于任何商业用途。
- 本项目基于第三方 OneBot v11 协议实现，与腾讯 QQ 及「小小修仙」游戏官方无关，未获得任何官方授权或支持。
- 使用本项目（含已废弃的 NapCat 版本）自动挂机可能违反 QQ 及游戏的相关协议与规则，由此引发的账号风控、封禁、虚拟财产损失或其他任何后果，均由使用者自行承担，作者不承担任何责任。
- 使用者应遵守当地法律法规，自行评估使用风险；若不同意以上条款，请勿使用本项目。

## 许可证

本项目采用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh) 许可证发布，条款要点：

- **署名（BY）**：使用本项目时须注明来源。
- **非商业性使用（NC）**：禁止将本项目或其衍生作品用于商业目的。
- **相同方式共享（SA）**：基于本项目的二次开发必须以相同协议（CC BY-NC-SA 4.0）开源发布。

完整法律文本见仓库根目录的 [LICENSE](LICENSE) 文件。
