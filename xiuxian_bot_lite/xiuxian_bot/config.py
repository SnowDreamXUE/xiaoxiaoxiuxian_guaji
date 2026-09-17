"""配置加载。配置文件和日志均位于项目根目录。"""

import json
import os
import sys

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
# 打包后配置放在 exe 旁边；开发环境配置放在项目根目录。
PROJECT_ROOT = (
    os.path.dirname(os.path.abspath(sys.executable))
    if getattr(sys, "frozen", False)
    else os.path.dirname(PACKAGE_DIR)
)
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        print(f"未找到配置文件 {CONFIG_PATH}，请复制 config.example.json 为 config.json 后填写")
        sys.exit(1)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读取配置文件失败：{exc}")
        sys.exit(1)

    missing = []
    if not cfg.get("group_id"):
        missing.append("group_id（修仙群群号）")
    if not str(cfg.get("self_qq") or ""):
        missing.append("self_qq（挂机号 QQ）")
    if not str(cfg.get("ws_url", "")).startswith(("ws://", "wss://")):
        missing.append("ws_url（NapCat 正向 WS 地址）")
    if missing:
        print("config.json 缺少必填项：" + "、".join(missing))
        sys.exit(1)
    return cfg
