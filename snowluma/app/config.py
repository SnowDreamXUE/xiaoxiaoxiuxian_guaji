# -*- coding: utf-8 -*-
"""SnowLuma 配置加载与项目路径。"""

import json
import logging
import os
import re
import sys

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PACKAGE_DIR)
# 所有配置文件统一存放在 config/ 文件夹
CONFIG_DIR = os.path.join(PROJECT_ROOT, "config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DUAL_PARTNERS_PATH = os.path.join(CONFIG_DIR, "dual_partners.json")
CUSTOM_COMMANDS_PATH = os.path.join(CONFIG_DIR, "custom_commands.json")
CAPTCHA_AI_PATH = os.path.join(CONFIG_DIR, "captcha_ai.json")

# 通用指令执行时间格式：HH:MM（24 小时制）
CUSTOM_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

logger = logging.getLogger("snowluma")


def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        print(f"未找到配置文件 {CONFIG_PATH}，请先复制 config/ex_config.json 为 config/config.json 并填写")
        sys.exit(1)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    ws_url = str(cfg.get("ws_url", "")).strip()
    if not ws_url.startswith(("ws://", "wss://")):
        print("config.json 的 ws_url 必须是 ws:// 或 wss:// 地址")
        sys.exit(1)
    cfg["ws_url"] = ws_url
    cfg.setdefault("access_token", "")
    required = ("group_id", "self_qq")
    missing = [key for key in required if not cfg.get(key)]
    if missing:
        print("config.json 缺少必填项：" + "、".join(missing))
        sys.exit(1)
    mode = str(cfg.get("captcha_notify_mode") or "group").strip().lower()
    if mode not in ("group", "private"):
        print("config.json 的 captcha_notify_mode 只能是 group 或 private")
        sys.exit(1)
    cfg["captcha_notify_mode"] = mode
    default_state = str(cfg.get("default_state") or "闭关").strip()
    if default_state not in ("闭关", "宗门闭关"):
        print("config.json 的 default_state 只能是 闭关 或 宗门闭关")
        sys.exit(1)
    cfg["default_state"] = default_state
    # 探索类型：秘境 / 秘域；显式 null 表示不自动探索；旧配置缺省时保持秘境
    if "realm_type" in cfg:
        raw_realm = cfg.get("realm_type")
        if raw_realm is None:
            cfg["realm_type"] = None
        else:
            realm_type = str(raw_realm).strip()
            if realm_type not in ("秘境", "秘域"):
                print("config.json 的 realm_type 只能是 秘境、秘域 或 null（不自动探索）")
                sys.exit(1)
            cfg["realm_type"] = realm_type
    else:
        cfg["realm_type"] = "秘境"
    # 手动触发「探索秘域」后由地图面板接管流程；notice 控制是否回群提示
    for key in ("manual_secret_realm", "manual_secret_realm_notice"):
        value = cfg.get(key, True)
        if not isinstance(value, bool):
            print(f"config.json 的 {key} 只能是 true 或 false")
            sys.exit(1)
        cfg[key] = value
    master_qq = str(cfg.get("master_qq") or "").strip()
    if master_qq and not master_qq.isdigit():
        print("config.json 的 master_qq 只能是 QQ 号数字")
        sys.exit(1)
    cfg["master_qq"] = int(master_qq) if master_qq else None
    cfg.setdefault("dual_cultivation", False)
    dual_time = str(cfg.get("dual_time") or "07:30").strip()
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", dual_time)
    if not match:
        print("config.json 的 dual_time 必须是 HH:MM 格式，例如 07:30")
        sys.exit(1)
    cfg["dual_time"] = dual_time
    # 自动赠送灵石：名单玩家 @挂机号 发送「接收码」时自动赠送满上限灵石
    cfg.setdefault("auto_gift_enabled", False)
    if not isinstance(cfg["auto_gift_enabled"], bool):
        print("config.json 的 auto_gift_enabled 只能是 true 或 false")
        sys.exit(1)
    raw_gift_whitelist = cfg.get("auto_gift_whitelist", [])
    if not isinstance(raw_gift_whitelist, list) or not all(
            str(q).strip().isdigit() for q in raw_gift_whitelist):
        print("config.json 的 auto_gift_whitelist 必须是 QQ 号数组")
        sys.exit(1)
    cfg["auto_gift_whitelist"] = [str(q).strip() for q in raw_gift_whitelist]
    cfg.setdefault("reconnect_initial_seconds", 5)
    cfg.setdefault("reconnect_max_seconds", 60)
    cfg.setdefault("send_interval", 2.0)
    cfg.setdefault("api_timeout", 15)
    cfg.setdefault("reply_timeout", 60)
    cfg.setdefault('captcha_ai_enabled', True)
    cfg.setdefault('captcha_ai_api_key', '')
    cfg.setdefault('captcha_ai_base_url', 'https://api.siliconflow.cn/v1')
    cfg.setdefault('captcha_ai_model', 'Qwen/Qwen3-VL-32B-Instruct')
    cfg.setdefault('captcha_ai_timeout', 60)
    cfg.setdefault('captcha_ai_confidence_threshold', 0.80)
    cfg.setdefault('captcha_click_action', 'click_inline_keyboard_button')
    return cfg


def load_captcha_ai():
    """读取验证码多 AI 配置 captcha_ai.json → dict 或 None。

    文件缺失、损坏或格式错误均返回 None 并记录原因；
    此时视为不启用 AI 验证，遇验证码转人工兜底。
    """
    if not os.path.exists(CAPTCHA_AI_PATH):
        return None
    try:
        with open(CAPTCHA_AI_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.error("验证码 AI 配置读取失败（不启用 AI 验证）：%s", e)
        return None
    if not isinstance(data, dict):
        logger.error("验证码 AI 配置格式错误：顶层必须是对象（不启用 AI 验证）")
        return None
    return data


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


def load_custom_commands() -> list:
    """读取通用指令配置 custom_commands.json → [{time, command, count, interval}]。

    文件缺失或无有效项时返回 []（功能停用，不影响主流程）。
    """
    if not os.path.exists(CUSTOM_COMMANDS_PATH):
        return []
    try:
        with open(CUSTOM_COMMANDS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.error("通用指令配置读取失败：%s", e)
        return []
    if not isinstance(data, list):
        logger.error("通用指令配置格式错误：顶层必须是数组")
        return []
    entries = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            logger.warning("通用指令第 %d 项不是对象，已跳过", idx)
            continue
        time_str = str(item.get("time", "")).strip()
        command = str(item.get("command", "")).strip()
        if not CUSTOM_TIME_RE.match(time_str) or not command:
            logger.warning(
                "通用指令第 %d 项缺少有效 time/command，已跳过", idx)
            continue
        try:
            count = int(item.get("count", 1))
            interval = float(item.get("interval", 0))
        except (TypeError, ValueError):
            logger.warning(
                "通用指令第 %d 项 count/interval 不是数字，已跳过", idx)
            continue
        if count < 1 or interval < 0:
            logger.warning(
                "通用指令第 %d 项 count/interval 非法，已跳过", idx)
            continue
        entries.append({
            "time": time_str,
            "command": command,
            "count": count,
            "interval": interval,
        })
    return entries
