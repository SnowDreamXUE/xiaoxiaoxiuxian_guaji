# -*- coding: utf-8 -*-
"""SnowLuma 启动入口。"""

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta

from .bot import SnowLumaBot
from .config import load_config
from .log_setup import setup_logging

logger = logging.getLogger("snowluma")


async def _run_with_retries(fn, description: str, attempts: int = 3):
    """执行可恢复的定时流程，失败后按固定间隔重试。"""
    for attempt in range(1, attempts + 1):
        try:
            await fn()
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("%s异常（第 %d 次尝试）", description, attempt)
            if attempt < attempts:
                await asyncio.sleep(300)


async def main():
    cfg = load_config()
    setup_logging(
        cfg.get("log_file", "log/snowluma.log"),
        debug=cfg.get("debug", False),
        backup_days=int(cfg.get("log_backup_days", 30)),
    )

    bot = SnowLumaBot(cfg)
    ws_task = asyncio.create_task(bot.client.run())
    logger.info(
        "SnowLuma 挂机脚本启动（群 %s，挂机号 %s），目标地址：%s",
        cfg["group_id"],
        cfg["self_qq"],
        cfg["ws_url"],
    )

    try:
        await bot.client.online.wait()

        try:
            login = await bot.client.call_api("get_login_info")
            logger.info(
                "SnowLuma 登录号：%s(%s)",
                login.get("nickname"),
                login.get("user_id"),
            )
            if str(login.get("user_id")) != str(cfg["self_qq"]):
                logger.warning(
                    "配置 self_qq=%s 与实际登录号不一致，已自动校正为 %s",
                    cfg["self_qq"],
                    login.get("user_id"),
                )
                cfg["self_qq"] = login["user_id"]
            cfg["self_name"] = login.get("nickname") or ""
        except Exception as error:
            logger.error("获取 SnowLuma 登录号失败：%s（将继续使用配置值）", error)

        logger.info("等待 5 秒让连接稳定后开始挂机流程")
        await asyncio.sleep(5)
        bot._spawn(bot.custom_commands_loop())
        await _run_with_retries(bot.run_daily, "每日流程")

        if cfg.get("market_monitor", True):
            await bot.set_market_monitor(True)
        else:
            logger.info("坊市监控未开启（config.json market_monitor=false）")

        schedule_items = [
            (int(cfg.get("daily_hour", 8)), 0, bot.run_daily, "每日流程"),
            (12, 31, bot.explore_secret_realm, "秘境探索"),
            (22, 0, bot.nightly_check, "晚间查漏"),
            # 双修调度始终注册：默认状态取自配置，运行时由管理员指令开关
            (int(cfg["dual_time"][:2]), int(cfg["dual_time"][3:5]),
             bot.run_dual_cultivation, "双修"),
        ]
        if not cfg.get("dual_cultivation", False):
            logger.info("双修默认关闭（config.json dual_cultivation=false），"
                        "可通过管理员指令开启")

        while True:
            now = datetime.now()
            upcoming = []
            for hour, minute, fn, description in schedule_items:
                target = now.replace(
                    hour=hour,
                    minute=minute,
                    second=0,
                    microsecond=0,
                )
                if target <= now:
                    target += timedelta(days=1)
                upcoming.append((target, fn, description))

            next_target, next_fn, next_description = min(
                upcoming,
                key=lambda item: item[0],
            )
            wait_seconds = (next_target - datetime.now()).total_seconds()
            logger.info(
                "下一次执行：%s @ %s（%.1f 小时后）",
                next_description,
                next_target.strftime("%m-%d %H:%M"),
                wait_seconds / 3600,
            )
            await asyncio.sleep(wait_seconds)
            await _run_with_retries(next_fn, next_description)
    finally:
        bot.client.stop()
        for task in list(bot._bg_tasks):
            task.cancel()
        if bot._bg_tasks:
            await asyncio.gather(*bot._bg_tasks, return_exceptions=True)
        if not ws_task.done():
            ws_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await ws_task
