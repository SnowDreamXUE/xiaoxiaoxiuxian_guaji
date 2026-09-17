"""启动与每日调度。"""

import asyncio
import logging
from datetime import datetime, timedelta

from .bot import XiuxianBot
from .config import load_config
from .log_setup import setup_logging

logger = logging.getLogger("xiuxian")


async def _run_with_retries(bot: XiuxianBot, cfg: dict):
    attempts = int(cfg.get("task_retry_count", 3))
    retry_delay = int(cfg.get("task_retry_delay_seconds", 300))
    for attempt in range(1, attempts + 1):
        try:
            await bot.run_daily()
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("每日流程异常（第 %d/%d 次）", attempt, attempts)
            if attempt < attempts:
                await asyncio.sleep(retry_delay)


async def main():
    cfg = load_config()
    setup_logging(
        cfg.get("log_file", "log/xiuxian_bot.log"),
        debug=cfg.get("debug", False),
        backup_days=int(cfg.get("log_backup_days", 30)),
    )
    bot = XiuxianBot(cfg)
    ws_task = asyncio.create_task(bot.napcat.run())
    try:
        await bot.napcat.online.wait()
        try:
            login = await bot.napcat.call_api("get_login_info")
            if login.get("user_id"):
                cfg["self_qq"] = login["user_id"]
            cfg["self_name"] = login.get("nickname") or ""
            logger.info("NapCat 登录号：%s(%s)", cfg["self_name"], cfg["self_qq"])
        except Exception:
            logger.exception("获取 NapCat 登录号失败，继续使用配置值")
        await asyncio.sleep(float(cfg.get("startup_delay_seconds", 5)))
        await _run_with_retries(bot, cfg)

        while True:
            now = datetime.now()
            hour = int(cfg.get("daily_hour", 8))
            next_run = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if next_run <= now:
                next_run += timedelta(days=1)
            delay = (next_run - datetime.now()).total_seconds()
            logger.info("下一次四项日常：%s（%.1f 小时后）", next_run.strftime("%m-%d %H:%M"), delay / 3600)
            await asyncio.sleep(max(1, delay))
            await _run_with_retries(bot, cfg)
    finally:
        bot.napcat.stop()
        ws_task.cancel()
        await asyncio.gather(ws_task, return_exceptions=True)

