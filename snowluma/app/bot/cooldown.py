# -*- coding: utf-8 -*-
"""冷却类任务：灵田收取、游历感悟与被传功。"""

import asyncio
import logging
from datetime import datetime, timedelta
from ..parsers import (
    parse_farm,
    parse_youlai,
    parse_beichuangong,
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

    async def _beichuangong_go(self):
        """@师父请求被传功（需已持有 op_lock）"""
        if not self._beichuangong_enabled:
            logger.info("传功提醒已关闭，跳过被传功")
            return
        master = self.cfg.get("master_qq")
        if not master:
            logger.warning("检测到被传功但未配置 master_qq，跳过")
            return
        try:
            r = await self.cmd(f"[CQ:at,qq={int(master)}]")
        except asyncio.TimeoutError:
            logger.warning("被传功：@师父 后未收到游戏回复，忽略")
            return
        if "冷却" in r or "时间未到" in r or "还没到" in r:
            logger.warning("被传功仍在冷却：%s", r[:80])
        else:
            logger.info("被传功 ✔：%s", r[:80])

    def schedule_beichuangong(self, delay_seconds: float):
        """定时执行被传功（冷却低于 4 小时时安排）"""
        async def _runner():
            await asyncio.sleep(delay_seconds)
            async with self.op_lock:
                await self._beichuangong_go()
        due = datetime.now() + timedelta(seconds=delay_seconds)
        logger.info("被传功：已安排定时执行，到期 %s", due.strftime("%m-%d %H:%M"))
        self._spawn(_runner())

    def set_beichuangong_enabled(self, enabled: bool) -> str:
        """运行时开关被传功提醒；返回给管理员的状态描述。"""
        if enabled and not self.cfg.get("master_qq"):
            logger.warning("开启传功提醒失败：未配置 master_qq")
            return "开启失败：未配置 master_qq"
        changed = self._beichuangong_enabled != enabled
        self._beichuangong_enabled = enabled
        state = "已开启" if enabled else "已关闭"
        suffix = "" if changed else "（当前已是该状态）"
        logger.info("传功提醒%s", state)
        return f"{state}{suffix}"

    async def handle_cooldown_tasks(self, daily_text: str):
        """处理冷却类任务：被传功/游历感悟（ready→立即 / 冷却<4h→定时）、灵田（清单可收取→收）"""
        # 被传功（拜师后替代游历感悟；未拜师时清单中无该行）
        st_b, td_b = parse_beichuangong(daily_text)
        if st_b is not None and not self._beichuangong_enabled:
            logger.info("传功提醒已关闭，跳过被传功")
            st_b, td_b = None, None
        if st_b == "ready":
            logger.info("被传功：可被传功")
            await self._beichuangong_go()
        elif st_b == "cooldown":
            if td_b <= timedelta(hours=4):
                # 加 2 分钟缓冲，避免冷却刚结束就发送被拒
                self.schedule_beichuangong(td_b.total_seconds() + 120)
            else:
                logger.info("被传功：冷却剩余 %s（≥4小时，不安排定时）", td_b)
        else:
            # 游历感悟（未拜师时的对应项）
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
