# 简化版小小修仙机器人

这是一个面向 VMware 虚拟机 + NapCat 的精简版本，只执行以下四项每日任务：

- 修仙签到
- 宗门丹药领取
- 宗门任务完成（优先除魔令、宗门密令）
- 悬赏令完成（成功率优先，成功率相同取修为奖励更高者）

验证码处理与原版一致：检测到表情验证码后暂停新指令，@ `admin_qq` 通知管理员使用挂机号人工点击；检测到包含“奖励”和“灵石”的验证通过消息后恢复流程。

## 文件结构

```text
xiuxian_bot_lite/
├── .venv/                 # 独立虚拟环境（创建后生成）
├── config.example.json    # 配置模板
├── requirements.txt
├── run.py
├── log/                   # 日志目录（自动创建）
└── xiuxian_bot/
    ├── bot.py             # 四项任务与验证码流程
    ├── napcat.py          # OneBot v11 正向 WebSocket
    ├── parsers.py         # 日常和任务回复解析
    ├── config.py
    ├── log_setup.py
    └── main.py
```

## VMware / NapCat 部署

1. 确认 NapCat 已登录 QQ，并在 NapCat 网络配置中创建 OneBot v11「正向 WebSocket」。
2. 如果机器人和 NapCat 在同一台虚拟机，建议监听 `127.0.0.1:3001`；如果分开部署，填写虚拟机可访问的私网 IP，并配置防火墙放行端口。
3. 在本目录创建环境并安装依赖：

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

4. 复制配置模板：

   ```powershell
   Copy-Item config.example.json config.json
   ```

5. 填写 `config.json`：

   | 配置项 | 说明 |
   |---|---|
   | `ws_url` | NapCat 正向 WS 地址，例如 `ws://127.0.0.1:3001` |
   | `access_token` | NapCat 设置 token 时填写，否则留空 |
   | `group_id` | 修仙群群号 |
   | `self_qq` | 挂机号 QQ，启动后会用 NapCat 登录号自动校正 |
   | `bot_qq` | 小小的 QQ；填写后只接收它的回复 |
   | `admin_qq` | 验证码通知对象，建议填写 |
   | `daily_hour` | 每日任务执行小时，默认 8 点 |
   | `send_interval` | 发消息间隔，默认 2 秒 |

6. 启动：

   ```powershell
   .venv\Scripts\python run.py
   ```

启动时会立即执行一次四项日常，先发送一次 `日常` 读取状态，再根据各指令的成功回复判断完成情况，不重复发送收尾 `日常`；之后每天在 `daily_hour` 再执行一次。进程断线会自动重连，悬赏令进行中重启后会等待结束通知并结算。

## 注意事项

- 首次运行前必须在 `config.json` 填好群号、挂机号和 WS 地址。
- `bot_qq` 建议填写，避免其他消息混入回复队列。
- `admin_qq` 未填写时仍会暂停验证码流程，但无法发送人工处理通知。
- `config.json`、日志和 `.venv` 不应提交到代码仓库。
