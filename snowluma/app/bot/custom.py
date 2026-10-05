# -*- coding: utf-8 -*-
"""通用指令：按 custom_commands.json 配置的时间顺序发送自定义指令。"""

import asyncio
import logging
from datetime import datetime

from ..config import load_custom_commands

# 空闲时的最大等待秒数：期间会重新加载配置，便于热更新新增指令
RELOAD_SECONDS = 3600

logger = logging.getLogger("snowluma")


def _today_at(time_str: str, now: datetime):
    """把已校验的 HH:MM 转成今天的 datetime；解析失败返回 None。"""
    try:
        hour_str, minute_str = time_str.split(":")
        return now.replace(
            hour=int(hour_str),
            minute=int(minute_str),
            second=0,
            microsecond=0,
        )
    except ValueError:
        return None


class CustomCommandsMixin:
    async def custom_commands_loop(self):
        """通用指令调度循环：执行到点指令并等待最近的未来执行时间。"""
        self._custom_done = {}  # 日期 → 已执行 {(time, command)}
        announced = False
        first_round = True
        while True:
            entries = load_custom_commands()
            if entries and not announced:
                logger.info("通用指令调度已启动，共 %d 条", len(entries))
                announced = True
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            done = self._custom_done.setdefault(today, set())
            for day in list(self._custom_done):
                if day != today:
                    del self._custom_done[day]

            due = []
            next_target = None
            for entry in entries:
                key = (entry["time"], entry["command"])
                if key in done:
                    continue
                target = _today_at(entry["time"], now)
                if target is None:
                    continue
                if target <= now:
                    due.append((target, entry))
                elif next_target is None or target < next_target:
                    next_target = target

            if first_round:
                # 启动时已过执行时间的指令不补发，直接跳过
                for _, entry in due:
                    done.add((entry["time"], entry["command"]))
                    logger.info(
                        "通用指令 %s（%s）已过今日执行时间，跳过",
                        entry["command"], entry["time"])
                due = []
                first_round = False

            if due:
                due.sort(key=lambda item: item[0])
                for _, entry in due:
                    await self._run_custom_entry(entry)
                    done.add((entry["time"], entry["command"]))
                continue

            wait_seconds = RELOAD_SECONDS
            if next_target is not None:
                wait_seconds = min(
                    wait_seconds,
                    max(0.0, (next_target - datetime.now()).total_seconds()),
                )
            await asyncio.sleep(wait_seconds)

    async def _run_custom_entry(self, entry):
        """执行单条通用指令：发送 count 次，相邻两次间隔 interval 秒。"""
        command = entry["command"]
        count = entry["count"]
        interval = entry["interval"]
        for i in range(1, count + 1):
            async with self.op_lock:
                try:
                    r = await self.cmd(command)
                    logger.info(
                        "通用指令 %s（%d/%d）完成：%s",
                        command, i, count,
                        r.strip().replace("\n", " ")[:60],
                    )
                except asyncio.CancelledError:
                    raise
                except asyncio.TimeoutError:
                    logger.error(
                        "通用指令 %s（%d/%d）等待回复超时，跳过该次",
                        command, i, count)
                except Exception as error:
                    logger.exception(
                        "通用指令 %s（%d/%d）执行异常：%s",
                        command, i, count, error)
            if i < count and interval > 0:
                logger.info(
                    "通用指令 %s 等待 %.0f 秒后发送下一次",
                    command, interval)
                await asyncio.sleep(interval)
