# -*- coding: utf-8 -*-
"""配置加载与项目路径"""

import json
import os
import sys

# 包位于 项目根/xiuxian_bot/，配置与日志均在项目根目录
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PACKAGE_DIR)
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        print(f"未找到配置文件 {CONFIG_PATH}，请先填写")
        sys.exit(1)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    missing = []
    if not cfg.get("group_id"):
        missing.append("group_id（修仙群群号）")
    if not str(cfg.get("self_qq")):
        missing.append("self_qq（挂机号QQ）")
    if not str(cfg.get("ws_url", "")).startswith("ws"):
        missing.append("ws_url（NapCat 正向WS地址，如 ws://1.2.3.4:3001）")
    if missing:
        print("config.json 缺少必填项：" + "、".join(missing))
        sys.exit(1)
    return cfg
