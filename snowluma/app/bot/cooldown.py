# -*- coding: utf-8 -*-
"""冷却类任务：灵田收取与游历感悟。"""

import asyncio
import logging
from datetime import datetime, timedelta
from ..parsers import (
    parse_farm,
    parse_youlai,
)

logger = logging.getLogger("snowluma")


class CooldownMixin:
    async def _farm_collect(self):
        """发送「灵田收取」并校验（需已持有 op_lock）"""
        r = await self.cmd("灵田收取")
        if "灵药丰收" in r:
            logger.info("灵田收取 ✔（%s）", r.split("\n")[1][:40] if "\n" in r else r[:60])
        else:
            logger.warning("灵田收取返回：%s", r[:100])

    async def collect_farm(self):
        async with self.op_lock:
            await self._farm_collect()

    async def _youlai_go(self):
        """发送「游历感悟」（需已持有 op_lock）"""
        r = await self.cmd("游历感悟")
        if "冷却" in r or "时间未到" in r or "还没到" in r:
            logger.warning("游历感悟仍在冷却：%s", r[:80])
        else:
            logger.info("游历感悟 ✔：%s", r[:80])

    def schedule_youlai(self, delay_seconds: float):
        """定时执行游历感悟（冷却低于 4 小时时安排）"""
        async def _runner():
            await asyncio.sleep(delay_seconds)
            async with self.op_lock:
                await self._youlai_go()
        due = datetime.now() + timedelta(seconds=delay_seconds)
        logger.info("游历感悟：已安排定时执行，到期 %s", due.strftime("%m-%d %H:%M"))
        self._spawn(_runner())

    async def handle_cooldown_tasks(self, daily_text: str):
        """处理冷却类任务：游历感悟（ready→立即 / 冷却<4h→定时）、灵田（清单可收取→收）"""
        # 游历感悟
        st_y, td = parse_youlai(daily_text)
        if st_y == "ready":
            logger.info("游历感悟：可外出游历")
            await self._youlai_go()
        elif st_y == "cooldown":
            if td <= timedelta(hours=4):
                # 加 2 分钟缓冲，避免冷却刚结束就发送被拒
                self.schedule_youlai(td.total_seconds() + 120)
            else:
                logger.info("游历感悟：冷却剩余 %s（≥4小时，不安排定时）", td)
        else:
            logger.debug("游历感悟：日常清单中未识别到该行")
        # 灵田收取（清单显示可收取时主动收；成熟推送由被动监听处理）
        st_f, _ = parse_farm(daily_text)
        if st_f == "ready":
            logger.info("灵田：清单显示可收取")
            await self._farm_collect()
        elif st_f == "cooldown":
            logger.info("灵田：成长中，等待成熟提醒")
