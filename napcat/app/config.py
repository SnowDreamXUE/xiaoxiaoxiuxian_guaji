# -*- coding: utf-8 -*-
"""配置加载与项目路径"""

import json
import logging
import os
import sys

# 包位于 项目根/napcat/app/，配置与日志均在 napcat/ 目录
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PACKAGE_DIR)
CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.json")
DUAL_PARTNERS_PATH = os.path.join(PROJECT_ROOT, "dual_partners.json")

logger = logging.getLogger("xiuxian")


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        print(f"未找到配置文件 {CONFIG_PATH}，请先填写")
        sys.exit(1)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    missing = []
    invalid = []
    if not cfg.get("group_id"):
        missing.append("group_id（修仙群群号）")
    if not str(cfg.get("self_qq")):
        missing.append("self_qq（挂机号QQ）")
    if not str(cfg.get("ws_url", "")).startswith("ws"):
        missing.append("ws_url（NapCat 正向WS地址，如 ws://1.2.3.4:3001）")
    captcha_notify_mode = str(cfg.get("captcha_notify_mode") or "group").strip().lower()
    if captcha_notify_mode not in ("group", "private"):
        invalid.append("captcha_notify_mode（只能是 group 或 private）")
    else:
        # 旧配置没有该字段时按群聊处理；同时统一大小写和首尾空格。
        cfg["captcha_notify_mode"] = captcha_notify_mode
    default_state = str(cfg.get("default_state") or "闭关").strip()
    if default_state not in ("闭关", "宗门闭关"):
        invalid.append("default_state（只能是 闭关 或 宗门闭关）")
    else:
        cfg["default_state"] = default_state
    cfg.setdefault("dual_cultivation", False)
    cfg.setdefault("send_interval", 2.0)
    cfg.setdefault("api_timeout", 15)
    cfg.setdefault("reply_timeout", 60)
    if missing:
        print("config.json 缺少必填项：" + "、".join(missing))
        sys.exit(1)
    if invalid:
        print("config.json 配置项无效：" + "、".join(invalid))
        sys.exit(1)
    return cfg


def load_dual_partners():
    """读取双修道号名单 dual_partners.json → [(道号, 次数)]。

    格式：[{"id": "道号", "count": 次数}, ...]；文件缺失或无有效项时返回 []。
    """
    if not os.path.exists(DUAL_PARTNERS_PATH):
        logger.warning("未找到双修名单 %s", DUAL_PARTNERS_PATH)
        return []
    try:
        with open(DUAL_PARTNERS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.error("双修名单读取失败：%s", e)
        return []
    if not isinstance(data, list):
        logger.error("双修名单格式错误：顶层必须是数组")
        return []
    partners = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            logger.warning("双修名单第 %d 项不是对象，已跳过", idx)
            continue
        dao_id = str(item.get("id", "")).strip()
        count = item.get("count")
        if (not dao_id or not isinstance(count, int)
                or isinstance(count, bool) or count <= 0):
            logger.warning("双修名单第 %d 项缺少有效 id/count，已跳过", idx)
            continue
        partners.append((dao_id, count))
    return partners
