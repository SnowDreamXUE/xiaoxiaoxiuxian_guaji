# -*- coding: utf-8 -*-
"""启动与调度：启动时跑一次日常 + 定时任务（8:00 日常 / 12:31 秘境 / 22:00 晚间查漏）"""

import asyncio
import logging
from datetime import datetime, timedelta

from .bot import XiuxianBot
from .config import load_config
from .log_setup import setup_logging

logger = logging.getLogger("xiuxian")


async def main():
    cfg = load_config()
    setup_logging(cfg.get("log_file", "xiuxian_bot.log"),
                  debug=cfg.get("debug", False),
                  backup_days=int(cfg.get("log_backup_days", 30)))
    logger.info("小小修仙挂机脚本启动（群 %s，挂机号 %s）", cfg["group_id"], cfg["self_qq"])
    bot = XiuxianBot(cfg)
    ws_task = asyncio.create_task(bot.napcat.run())
    await bot.napcat.online.wait()
    # 自动获取登录号并校正 self_qq（@ 检测依赖此值）
    try:
        login = await bot.napcat.call_api("get_login_info")
        logger.info("NapCat 登录号：%s(%s)", login.get("nickname"), login.get("user_id"))
        if str(login.get("user_id")) != str(cfg["self_qq"]):
            logger.warning("配置 self_qq=%s 与实际登录号不一致，已自动校正为 %s",
                           cfg["self_qq"], login.get("user_id"))
            cfg["self_qq"] = login["user_id"]
        cfg["self_name"] = login.get("nickname") or ""
    except Exception as e:
        logger.error("获取登录号失败：%s（将继续使用配置值）", e)
    logger.info("等待 5 秒让连接稳定后开始…")
    await asyncio.sleep(5)

    # 启动时立即跑一次日常（状态驱动：已完成项自动跳过）
    for attempt in range(1, 4):
        try:
            await bot.run_daily()
            break
        except Exception:
            logger.exception("每日流程异常（第 %d 次尝试）", attempt)
            await asyncio.sleep(300)

    # 坊市监控：每 8 分钟巡查收藏物品（0:00–9:00 静默），config 可开关
    if cfg.get("market_monitor", True):
        await bot.set_market_monitor(True)
    else:
        logger.info("坊市监控未开启（config.json market_monitor=false）")

    # 每日定时任务表：(时, 分, 任务协程, 描述)
    schedule_items = [
        (int(cfg.get("daily_hour", 8)), 0, bot.run_daily, "每日流程"),
        (12, 31, bot.explore_secret_realm, "秘境探索"),
        (22, 0, bot.nightly_check, "晚间查漏"),
    ]
    if cfg.get("dual_cultivation", False):
        schedule_items.append((10, 0, bot.run_dual_cultivation, "双修"))
    else:
        logger.info("双修功能未开启（config.json dual_cultivation=false）")

    while True:
        now = datetime.now()
        # 计算各任务下一次触发时间（今天已过则顺延明天）
        upcoming = []
        for hour, minute, fn, desc in schedule_items:
            t = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if t <= now:
                t += timedelta(days=1)
            upcoming.append((t, fn, desc))
        next_t, next_fn, next_desc = min(upcoming, key=lambda x: x[0])
        wait = (next_t - datetime.now()).total_seconds()
        logger.info("下一次执行：%s @ %s（%.1f 小时后）",
                    next_desc, next_t.strftime("%m-%d %H:%M"), wait / 3600)
        await asyncio.sleep(wait)
        for attempt in range(1, 4):
            try:
                await next_fn()
                break
            except Exception:
                logger.exception("%s 异常（第 %d 次尝试）", next_desc, attempt)
                await asyncio.sleep(300)
