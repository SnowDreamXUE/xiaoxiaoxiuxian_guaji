# 小小修仙 QQ 挂机机器人（SnowLuma 版）

> 本项目仅供学习交流使用，自动挂机存在账号风控与封禁风险，使用前请阅读根目录 README 的[免责声明](../README.md#免责声明)。

运行在 VMware 虚拟机 SnowLuma 环境上的小小修仙自动挂机脚本。

SnowLuma 通过 OneBot v11 正向 WebSocket 与 QQ 服务通信，Windows 主机上的脚本连接虚拟机地址；业务流程、配置字段和 NapCat 版保持一致，方便切换和同步维护。

> 示例地址为 `ws://127.0.0.1:3001`。不同机器请根据虚拟机实际 IP 和端口修改 `config.json`。

## 功能

| 任务 | 说明 |
|---|---|
| 默认状态恢复 | 普通每日流程使用首次「日常」结果；悬赏令或秘境重启恢复结算后重新查询并继续执行剩余流程（剩余悬赏轮次、冷却任务与收尾），全部完成且空闲时恢复 `default_state` |
| 修仙签到 | 每日流程中自动检查并补做 |
| 宗门丹药 | 自动领取当日宗门丹药 |
| 宗门任务 | 按任务优先级执行，处理刷新冷却和状态恢复；清单解析兼容「进行中，剩 N/4 次」格式（任务进行中重启/接手也能正确补做剩余次数） |
| 悬赏令 | 按成功率和修为奖励选择任务，支持重启后恢复等待与结算 |
| 秘境/秘域探索 | 每日 12:31 按 `realm_type` 定时执行（共享每日次数），`null` 不自动探索；日常清单解析「剩 N 次」/「剩 N/M 次」与「今日已探」格式（剩 0 次视为已完成），启动或每日流程检测到还有剩余次数时立即补做探索；秘境按「道友已…：地点」结构判定进入；秘域通过按钮点击选区（地区优先选择当前域完整现世的隐藏路线，否则按低/中/高分类选取：禁区不选、高危最多 1 个、剩余名额优先中危再低危，至多 3 处；丹药按内置偏好选取，偏好无效时取最后 3 颗），选区期间触发验证码时验证通过后自动「秘域重选地区/秘域重选丹药」从头重试，「秘域出发」出发、「秘域结算」结算；结束提醒按任务上下文分流；支持重启恢复和进行中任务恢复；手动在群内发送「探索秘域」后，接管小小返回的地图面板继续自动流程（见下文「手动触发秘域接管」） |
| 双修 | 每日 07:30 按名单依次发送「双修 道号」；自身次数达上限直接停止，对方次数达上限切换下一位，名单遍历完停止；可由管理员指令运行时开关 |
| 通用指令 | 按 `custom_commands.json` 配置的时间自动发送自定义指令（如「切磋 道号」「山河遗迹签到」），支持次数与间隔 |
| 游历感悟/被传功 | 根据冷却状态执行或安排后续执行；拜师后「游历感悟」变为「被传功」，到点在群内 @ 师父（`master_qq`）请求传功，可由管理员指令运行时开关 |
| 灵田收取 | 清单主动收取，并响应“灵田已成熟”推送 |
| 灵界离线储存 | 接近上限时自动发送“挖灵石”结算 |
| 晚间查漏 | 每日 22:00 检查遗漏任务 |
| 坊市监控 | 按收藏物品巡查装备和技能，发现有货时通知管理员 |
| 药材上架 | 管理员发送 `/药材` 触发：发送「药材背包」解析当前页药材，逐个「确认坊市上架 名称 平均价格 数量」上架，收到成功回复后等待 3 秒发下一条；每轮上架完后重新获取背包继续，背包为空即完成（多页自动循环）；每个药材只发送一次指令，失败不重试；期间触发验证码按全局验证流程暂停并通过后继续 |
| 验证码处理 | 支持多视觉模型并发识别交叉判定（`config/captcha_ai.json`，答案一致直接采用、仅一个成功则采用、分歧时按置信度取最高）；文件缺失或损坏时不使用 AI，遇验证码转人工。识别或点击失败时通知管理员人工处理，通知注明提醒原因（未开启AI自动识别、AI自动验证失败、识别/点击异常等） |

脚本启动后会先查询登录信息、校正运行账号，然后立即执行一次状态驱动的每日流程。已经完成的任务会自动跳过，不会因为重启重复执行；普通每日流程直接使用首次「日常」查询结果，不会重复发送「日常」。悬赏令或秘境重启恢复结算后，会重新查询「日常」并继续执行剩余流程（剩余悬赏轮次、冷却任务与收尾复核），全部完成且当前为空闲时才恢复 `default_state`。

## 每日调度

| 时间或条件 | 任务 |
|---|---|
| 启动时 | 立即执行一次每日流程 |
| `daily_hour` | 执行每日流程，默认 `08:00` |
| `dual_time` | 双修时间，使用 `HH:MM` 格式，默认 `07:30`；开启 `dual_cultivation` 后执行 |
| `custom_commands.json` 配置时间 | 通用指令（独立后台调度，每小时重载配置） |
| `12:31` | 秘境/秘域探索（按 `realm_type`，`null` 时跳过）；已有探索流程（含手动接管）进行中时直接跳过，不发送「日常」或「探索秘域」 |
| `22:00` | 晚间查漏 |
| 09:00–24:00 | 坊市监控，开启后每 8 分钟巡查 |
| 被动推送 | 灵田成熟、离线储存提醒、长任务结束提醒 |

### 管理员指令

在群内 @挂机号 发送（仅 `admin_qq` 生效）：

| 指令 | 作用 |
|---|---|
| `/开启监控`、`/关闭监控` | 开启/关闭坊市监控（开启后立即巡查一轮） |
| `/开启传功提醒`、`/关闭传功提醒` | 运行时开关被传功（关闭后不再 @ 师父，重启后按 `master_qq` 恢复默认） |
| `/开启双修`、`/关闭双修` | 运行时开关每日 07:30 自动双修（重启后按 `dual_cultivation` 恢复默认） |
| `/药材` | 触发药材背包全量自动上架坊市（按平均价格），执行中重复发送会被拒绝；完成后群内通知上架结果 |

## 项目结构

```text
snowluma/
├── run.py                # 运行入口：python run.py
├── config/               # 配置文件统一存放
│   ├── config.json           # 本地运行配置，不提交到 Git
│   ├── ex_config.json        # 配置示例
│   ├── dual_partners.json    # 双修道号名单，不提交到 Git
│   ├── ex_dual_partners.json
│   ├── custom_commands.json  # 通用指令配置，不提交到 Git
│   ├── ex_custom_commands.json
│   ├── captcha_ai.json       # 验证码多 AI 配置，不提交到 Git
│   └── ex_captcha_ai.json
├── requirements.txt      # Python 依赖
├── app/
│   ├── config.py         # 配置读取、校验和项目路径
│   ├── log_setup.py      # 日志初始化与每日切割
│   ├── parsers.py        # 普通文本、CQ 码和 Markdown 消息解析
│   ├── snowluma.py       # SnowLuma OneBot WebSocket 客户端、重连和 API 回执
│   ├── bot/              # 挂机机器人（Mixin 按功能域拆分）
│   │   ├── __init__.py   # SnowLumaBot 组装
│   │   ├── base.py       # 共享状态、通知发送与指令收发
│   │   ├── messaging.py  # 消息路由、管理员指令、验证码与离线储存
│   │   ├── sect.py       # 宗门任务
│   │   ├── bounty.py     # 悬赏令
│   │   ├── cooldown.py   # 灵田收取、游历感悟、被传功
│   │   ├── dual.py       # 双修
│   │   ├── realm.py      # 秘境/秘域探索
│   │   ├── market.py     # 坊市监控
│   │   ├── herb.py       # 药材背包解析与自动上架
│   │   ├── daily.py      # 每日流程、晚间查漏
│   │   └── custom.py     # 通用指令调度
│   └── main.py           # 启动、登录同步和定时调度
└── log/                  # 运行时自动创建的日志目录
```

## 运行环境

- Python `3.11.x`
- 可访问 SnowLuma 虚拟机的 Windows 或 Linux 主机
- SnowLuma 已开启 OneBot v11 正向 WebSocket 服务
- QQ 账号已登录，且挂机号和小小修仙机器人位于目标群

SnowLuma 与 NapCat 使用独立的虚拟环境和配置文件，可以分别运行，不会共用 Python 依赖或运行状态。

## VMware 与 WebSocket 配置

1. 在 SnowLuma 中启用 OneBot v11 正向 WebSocket 服务。
2. 监听地址应允许脚本所在主机访问，例如 `0.0.0.0` 或虚拟机私网地址。
3. 确认端口映射和虚拟机防火墙已放行，例如端口 `3001`。
4. 在 SnowLuma 的 `config.json` 中填写虚拟机地址：

   ```json
   {
     "ws_url": "ws://<虚拟机IP>:3001",
     "access_token": ""
   }
   ```

5. 如果 SnowLuma 配置了访问令牌，将相同令牌填写到 `access_token`；未配置令牌时保持空字符串即可。

Windows 主机可以使用以下命令检查端口是否可访问：

```powershell
Test-NetConnection <虚拟机IP> -Port 3001
```

`TcpTestSucceeded` 为 `True` 后，再启动挂机脚本。

## 安装与启动

在项目根目录执行：

```powershell
cd snowluma
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item config\ex_config.json config\config.json
```

编辑 `snowluma/config/config.json`，至少填写：

- `ws_url`：SnowLuma 正向 WebSocket 地址
- `group_id`：修仙群群号
- `self_qq`：挂机号 QQ

建议同时填写：

- `bot_qq`：小小修仙机器人的 QQ，用于过滤其他群成员消息
- `admin_qq`：验证码和坊市通知的管理员 QQ

启动脚本：

```powershell
.venv\Scripts\python run.py
```

也可以使用模块方式启动：

```powershell
.venv\Scripts\python -m app
```

停止脚本时按 `Ctrl+C`。

## 配置说明

| 字段 | 必填 | 说明 |
|---|---:|---|
| `ws_url` | 是 | SnowLuma 正向 WebSocket 地址，必须以 `ws://` 或 `wss://` 开头 |
| `access_token` | 否 | SnowLuma 配置了 token 时填写，否则留空 |
| `group_id` | 是 | 修仙群群号 |
| `self_qq` | 是 | 挂机号 QQ；启动时会与 `get_login_info` 返回值校对 |
| `bot_qq` | 否 | 小小修仙机器人 QQ，建议填写 |
| `admin_qq` | 否 | 验证码和坊市通知接收人 |
| `captcha_notify_mode` | 否 | `group` 为群聊通知，`private` 为私聊通知，默认 `group` |
| `default_state` | 否 | 长流程重启恢复并确认日常全部完成、当前空闲时恢复的默认状态；普通每日流程也会在首次查询确认全部完成且空闲时恢复，可选 `闭关` 或 `宗门闭关`，默认 `闭关` |
| `realm_type` | 否 | 自动探索类型：`秘境` 或 `秘域`（两者共享每日次数）；`null` 表示不自动探索，全部手动操作；旧配置缺省该字段时保持 `秘境` |
| `manual_secret_realm` | 否 | 是否接管群内手动「探索秘域」后小小返回的地图面板，默认 `true`；关闭后仍需手动完成选区，12:31 定时探索不受影响 |
| `manual_secret_realm_notice` | 否 | 接管成功、面板过期、已有流程进行中等情况是否在群内 @ 触发者简短提示，默认 `true`；没有识别到人类触发者时不提示 |
| `master_qq` | 否 | 师父 QQ 号；拜师后日常清单的「游历感悟」会变为「被传功」，冷却结束时可被传功，脚本在群内 @ 该成员请求传功；已配置时默认开启、为 null 时默认关闭，可用 `/开启传功提醒`、`/关闭传功提醒` 运行时切换（不落盘，重启后恢复配置默认） |
| `daily_hour` | 否 | 每日流程执行小时，默认 `8` |
| `market_monitor` | 否 | 是否启动坊市监控，默认 `true` |
| `dual_cultivation` | 否 | 是否启用每日自动双修，默认 `false`；名单见 `dual_partners.json`；可用 `/开启双修`、`/关闭双修` 运行时切换（不落盘，重启后恢复配置默认） |
| `dual_time` | 否 | 双修执行时间，使用 `HH:MM` 格式，默认 `07:30`，例如 `08:15` |
| `send_interval` | 否 | 指令发送间隔，默认 `2.0` 秒 |
| `api_timeout` | 否 | OneBot API 回执超时，默认 `15` 秒 |
| `reply_timeout` | 否 | 等待小小回复超时，默认 `60` 秒 |
| `captcha_ai_enabled` | 否 | 是否启用验证码 AI 自动识别（总开关），默认 `true`；AI 列表在 `config/captcha_ai.json`，该文件缺失或损坏时不使用 AI，遇验证码转人工 |
| `captcha_click_action` | 否 | SnowLuma 点击 action，默认 `click_inline_keyboard_button` |
| `debug` | 否 | 是否输出调试日志，默认 `true` |
| `log_file` | 否 | 日志文件路径，默认 `log/snowluma.log` |
| `log_backup_days` | 否 | 日志保留天数，默认 `30` |

配置文件统一存放在 `snowluma/config/` 文件夹。`config.json` 含有群号、QQ 号和 token，已被 `.gitignore` 忽略。请只提交 `ex_config.json` 模板，不要提交真实配置。

### 秘域自选丹药

在 `snowluma/app/bot/realm.py` 中修改 `DOMAIN_PREFERRED_PILLS`，填写秘域备药面板上的丹药名称：

```python
DOMAIN_PREFERRED_PILLS = ["凝神丹"]
```

- 按列表顺序携带指定丹药；只配置一颗时只携带这一颗，不会补足三颗
- 名单为空或任一指定丹药未出现在当前面板时，自动改为携带面板最后三颗
- 修改后需重启脚本生效

### 手动触发秘域接管

在群内（`bot_qq` 所在群）手动发送「探索秘域」后，小小会返回带「【秘域探险」标题和地区按钮的地图面板。脚本识别该面板后自动接管，继续 地区选区 → 备药 →「秘域出发」→ 等待结束 →「秘域结算」，不需要再等 12:31 定时。

- 面板以 `message_id`/`message_seq` 去重，同一张面板只会被消费一次，重复推送不会触发第二次流程
- `time` 距今超过 120 秒的过期面板（如重连补推）不接管，避免误开新流程
- 已有秘域流程进行中（包括出发后的 60 分钟等待期）时，新面板会被丢弃并提示，12:31 定时也会直接跳过
- 提示仅在识别到人类触发者时 @ 对方；12:31 定时自行发送「探索秘域」不会产生提示
- `manual_secret_realm` 可关闭接管，`manual_secret_realm_notice` 可关闭群内提示（默认均开启）

### 双修名单

开启 `dual_cultivation` 后，每日按 `dual_time` 配置的时间，默认 07:30，按 `snowluma/config/dual_partners.json` 名单依次发送「双修 道号」：

```json
[
  { "id": "道号一", "count": 5 },
  { "id": "道号二", "count": 3 }
]
```

- `id` 为双修道号，`count` 为计划次数，按数组顺序依次执行
- 收到「道友今天双修次数已经到达上限！」：忽略名单剩余次数，直接停止
- 收到「对方今天双修次数已经到达上限！」：切换下一位；名单遍历完停止
- 名单文件已被 `.gitignore` 忽略，可复制 `config/ex_dual_partners.json` 后填写

### 通用指令

`snowluma/config/custom_commands.json` 配置自定义指令，到点后按配置顺序发送：

```json
[
  { "time": "10:30", "command": "山河遗迹签到", "count": 1, "interval": 5 },
  { "time": "14:00", "command": "切磋 张三", "count": 3, "interval": 300 }
]
```

- `time`：执行时间（24 小时制 `HH:MM`）；同一天同一指令只执行一次
- `command`：命令文本，原样发送到群
- `count`：发送次数，默认 `1`
- `interval`：相邻两次发送的间隔秒数，默认 `0`
- 执行顺序：先按时间升序，同一时间的多条按文件顺序依次发送
- 重启恢复：启动时已过执行时间的指令当日跳过，不补发
- 配置热加载：空闲时每小时自动重载（有待执行指令时仍精确等到点），无需重启脚本；文件缺失或为空时功能停用
- 指令回复超时不中断：单次等待超时记录日志后继续下一次发送

配置文件已被 `.gitignore` 忽略，可复制 `config/ex_custom_commands.json` 后填写。

### 药材自动上架

在群内 @挂机号 发送 `/药材`（仅 `admin_qq` 生效）后，脚本自动把药材背包中的全部药材上架坊市：

1. 发送「药材背包」，解析当前页各品阶药材的名称和数量
2. 逐个发送「确认坊市上架 名称 平均价格 数量」，收到「物品成功上架坊市」成功回复后等待 3 秒再发下一条
3. 当前页全部处理后重新发送「药材背包」获取剩余药材，循环上架直到背包解析不到药材（多页自动处理）

- 期间触发表情验证码时，按全局验证流程暂停（AI 识别或转人工），通过后自动继续
- 每个药材只发送一次上架指令，收到任意回复即判定结果；失败（如「数量不足」、超时无回复）不再重试，避免重复上架
- 每轮上架完后重新获取「药材背包」，显示为空即上架完成；流程结束或异常中止后在群内通知上架结果（含失败药材清单）

### 验证码多 AI 识别

`snowluma/config/captcha_ai.json` 配置多个视觉模型，遇图片验证码时并发识别并交叉判定：

```json
{
  "providers": [
    { "name": "主AI", "api_key": "sk-xxx", "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen3-VL-32B-Instruct" },
    { "name": "备用AI", "api_key": "sk-yyy", "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-VL-72B-Instruct" }
  ],
  "timeout": 60,
  "confidence_threshold": 0.80
}
```

- `providers`：AI 列表（数量不限，2 个、3 个均可），每项含 `name`（日志展示名）、`api_key`（必填，留空的项自动跳过）、`base_url`（OpenAI 兼容接口，默认硅基流动）、`model`（默认 `Qwen/Qwen3-VL-32B-Instruct`）
- 判定规则：超半数 AI 答案一致时采用多数答案（取其中置信度最高者，如 3 AI 中 2 家一致即获胜）；无多数（各家分歧或平票）时按置信度取最高；仅一个识别成功则采用该结果；各 AI 均需通过 `confidence_threshold` 才算成功；全部失败转人工并 @ 管理员
- `timeout` / `confidence_threshold`：全局超时与置信度阈值，默认 `60` / `0.80`
- 文件不存在、损坏或无有效 `api_key` 时视为不启用 AI，遇验证码直接转人工；`captcha_ai_enabled` 为 `false` 时同样不启用
- 配置文件已被 `.gitignore` 忽略，可复制 `config/ex_captcha_ai.json` 后填写

## SnowLuma 与 NapCat 的差异

| 项目 | SnowLuma | NapCat |
|---|---|---|
| 连接对象 | VMware 虚拟机中的 SnowLuma | NapCat QQ 服务 |
| 连接方式 | OneBot v11 正向 WebSocket | OneBot v11 正向 WebSocket |
| 主要差异 | 需要处理虚拟机 IP、端口和 Markdown 消息段 | 通常连接本机或云服务器地址 |
| 业务代码 | `app/bot/`（Mixin 子包）、`app/parsers.py` | `app/bot/`（Mixin 子包）、`app/parsers.py` |
| 运行环境 | `snowluma/.venv` | `napcat/.venv` |
| 配置文件 | `snowluma/config/config.json` | `napcat/config.json` |

SnowLuma 的传输层会把 `text`、CQ 码和 SnowLuma 的 `markdown` 消息统一转换成业务层文本，因此日常任务解析不依赖具体消息段格式。

## 日志与故障排查

日志默认写入 `snowluma/log/snowluma.log`，每天 0 点切割，旧日志按 `log_backup_days` 清理。

| 现象 | 排查方式 |
|---|---|
| 找不到配置文件 | 复制 `config/ex_config.json` 为 `config/config.json` 并填写必填项 |
| WebSocket 连接失败 | 检查虚拟机 IP、端口映射、防火墙和 `Test-NetConnection` 结果 |
| token 鉴权失败 | 检查 `access_token` 是否与 SnowLuma 服务端一致；无 token 时留空 |
| 收不到小小回复 | 检查 `group_id`、`self_qq`、`bot_qq`，并临时开启 `debug` 查看消息过滤日志 |
| 任务暂停并提示验证码 | 先查看 AI 识别/点击日志；AI 失败时按通知内容使用挂机号人工点击，验证通过后脚本会继续原任务 |
| 坊市没有巡查 | 检查 `market_monitor`、运行时间是否在 09:00–24:00，以及管理员开关指令 |
| 启动后没有立即执行 | 先查看日志中的连接和登录信息，再确认 `group_id` 与账号配置正确 |

## 开发说明

- WebSocket 连接、重连、发送限速和 API 回执位于 `app/snowluma.py`。
- 业务流程和任务状态机位于 `app/bot/`，按功能域拆分为 Mixin 模块（base/messaging/sect/bounty/cooldown/dual/realm/market/herb/daily）。
- 消息格式兼容和任务状态解析位于 `app/parsers.py`。
- 启动及定时任务位于 `app/main.py`。
- 新增解析规则时，建议使用真实聊天消息进行离线回放验证。
- NapCat 版说明见项目根目录的 [napcat/README.md](../napcat/README.md)。
