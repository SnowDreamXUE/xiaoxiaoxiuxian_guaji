# -*- coding: utf-8 -*-
"""双修：每日 10:00 按名单依次执行。"""

import logging
from ..config import load_dual_partners

logger = logging.getLogger("snowluma")


class DualMixin:
    async def run_dual_cultivation(self):
        """按双修名单依次发送「双修 道号」。

        - 「道友今天双修次数已经到达上限」：自身次数用尽，忽略名单剩余次数直接停止；
        - 「对方今天双修次数已经到达上限」：切换名单下一位，名单遍历完停止；
        - 其余回复视为一次正常双修，记录日志后继续。
        """
        if not self._dual_cultivation_enabled:
            logger.debug("双修功能未开启（运行时开关），跳过")
            return
        async with self.op_lock:
            partners = load_dual_partners()
            if not partners:
                logger.warning("双修名单为空（dual_partners.json 缺失或无有效项），跳过")
                return
            logger.info("========== 双修开始（名单 %d 人）==========", len(partners))
            for dao_id, count in partners:
                done = 0
                for _ in range(count):
                    r = await self.cmd(f"双修 {dao_id}")
                    if "道友今天双修次数已经到达上限" in r:
                        logger.info("自身双修次数已达上限，忽略名单剩余次数，停止双修")
                        logger.info("========== 双修结束 ==========")
                        return
                    if "对方今天双修次数已经到达上限" in r:
                        logger.info("道号「%s」对方双修次数已达上限，切换下一位", dao_id)
                        break
                    done += 1
                    logger.info("双修「%s」第 %d/%d 次：%s", dao_id, done, count, r[:60])
                if done >= count:
                    logger.info("道号「%s」计划次数已全部完成", dao_id)
            logger.info("========== 双修结束（名单已遍历）==========")

    def set_dual_cultivation_enabled(self, enabled: bool) -> str:
        """运行时开关双修；返回给管理员的状态描述。"""
        changed = self._dual_cultivation_enabled != enabled
        self._dual_cultivation_enabled = enabled
        state = "已开启" if enabled else "已关闭"
        suffix = "" if changed else "（当前已是该状态）"
        logger.info("双修%s", state)
        return f"{state}{suffix}"
