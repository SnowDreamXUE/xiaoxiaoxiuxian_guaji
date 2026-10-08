# -*- coding: utf-8 -*-
"""秘境/秘域探索：进入判定、等待结束提醒、结算与重启恢复。"""

import asyncio
import logging
from datetime import datetime
from ..parsers import (
    DailyStatus,
    daily_summary,
    parse_daily,
    parse_realm_entry,
)

# 重启后恢复进行中的秘境时，结束通知可能在脚本离线期间丢失；超时后尝试直接结算
REALM_RESUME_TIMEOUT = 4 * 60 * 60

logger = logging.getLogger("snowluma")


class RealmMixin:
    def _realm_type(self) -> str:
        """配置的自动探索类型：秘境 / 秘域 / 空字符串（不自动探索）。"""
        return str(self.cfg.get("realm_type") or "").strip()

    @staticmethod
    def _realm_refresh_passed() -> bool:
        now = datetime.now()
        return now.hour * 60 + now.minute >= 12 * 60 + 31

    async def _maybe_explore_secret_realm(
            self, st: DailyStatus, original_state: str):
        """根据已有日常结果，在刷新后补做当天尚未探索的秘境/秘域。"""
        if st.realm_done or not self._realm_refresh_passed():
            return
        realm_type = self._realm_type()
        if realm_type != "秘境":
            logger.info(
                "今日探索未完成，realm_type=%s，跳过自动补做",
                realm_type or "未配置")
            return
        logger.warning("今日秘境未探索，立即补做")
        await self._explore_secret_realm(st, original_state)

    async def explore_secret_realm(self):
        """秘境/秘域探索入口（12:31 定时）：按 realm_type 分发，null 时跳过。"""
        realm_type = self._realm_type()
        if not realm_type:
            logger.info("realm_type 未配置，跳过自动探索")
            return
        async with self.op_lock:
            r = await self.cmd("日常")
            st = parse_daily(r)
            if st.bounty_in_progress:
                # 悬赏进行中：先恢复结算，再按最新状态判断探索
                st = parse_daily(await self._resume_active_bounty())
            if realm_type == "秘境":
                if st.realm_in_progress:
                    await self._resume_active_secret_realm()
                elif st.realm_done:
                    logger.info("今日秘境已探索，跳过重复探索")
                else:
                    await self._explore_secret_realm(st)
                return
            # 秘域：流程待实现，仅查询状态占位（次数与秘境共享）
            logger.info("========== 秘域探索（流程待实现） ==========")
            if st.realm_in_progress:
                logger.warning("检测到探索进行中（可能为手动秘域），等待手动结算")
            elif st.realm_done:
                logger.info("今日秘境/秘域已探索，跳过")
            else:
                logger.info("今日尚未探索；秘域流程待实现，等待手动操作日志样本")

    async def _explore_secret_realm(
            self, status: DailyStatus = None, original_state: str = None):
        """秘境探索：进入和结算需持有 op_lock，等待结束提醒时临时释放。"""
        if self._realm_type() != "秘境":
            logger.info(
                "realm_type=%s，跳过秘境探索", self._realm_type() or "未配置")
            return
        logger.info("========== 秘境探索开始 ==========")
        # 前置：秘境探索需处于非闭关状态，记录原状态用于事后恢复
        if status is None:
            r = await self.cmd("日常")
            status = parse_daily(r)
        if original_state is None:
            original_state = status.state
        if status.state == "闭关中":
            await self.cmd("出关")
        elif status.state == "宗门闭关中":
            await self.cmd("宗门出关")
        self._drain_queue(self.realm_done_q)
        r = await self.cmd("探索秘境")
        # 标题持续变化（昭告/通告/诏令/启程/妖域通牒…），按「道友已…：地点」结构判定进入
        entered, realm_name, minutes = parse_realm_entry(r)
        if not entered:
            logger.warning("未能进入秘境（可能今日已探索）：%s", r[:100])
            await self._restore_seclusion(original_state)
            return
        if minutes is None:
            minutes = 120.0
        logger.info("已踏入秘境【%s】，探索时长 %.1f 分钟，等待结束提醒",
                    realm_name or "未知", minutes)
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=minutes * 60 + 300)
        except asyncio.TimeoutError:
            logger.warning("超时未收到秘境结束提醒，尝试直接结算")
        r = await self.cmd("秘境结算")
        logger.info("秘境结算：%s", r[:100])
        await self._restore_seclusion(original_state)

    async def _resume_active_secret_realm(self):
        """重启恢复进行中的秘境：等待结束通知后结算，返回结算后的日常回复。"""
        realm_type = self._realm_type()
        if realm_type != "秘境":
            logger.warning(
                "检测到探索进行中但 realm_type=%s，跳过自动恢复，请手动结算",
                realm_type or "未配置")
            return await self.cmd("日常")
        logger.warning("检测到秘境探索进行中，恢复等待结束通知")
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=REALM_RESUME_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("恢复秘境等待超时，尝试直接结算")
        r = await self.cmd("秘境结算")
        logger.info("重启恢复秘境结算：%s", r[:100])
        r = await self.cmd("日常")
        logger.info("秘境结算后复核：%s", daily_summary(parse_daily(r)))
        return r

    async def _restore_seclusion(self, original_state: str):
        """按原状态恢复闭关"""
        if original_state == "闭关中":
            await self.cmd("闭关")
            logger.info("已恢复闭关")
        elif original_state == "宗门闭关中":
            await self.cmd("宗门闭关")
            logger.info("已恢复宗门闭关")
