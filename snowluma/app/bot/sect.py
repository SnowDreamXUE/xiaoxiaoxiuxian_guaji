# -*- coding: utf-8 -*-
"""宗门任务：任务选择、60 秒刷新冷却与状态欠佳重试。"""

import asyncio
import logging
from ..parsers import (
    DailyStatus,
    parse_cooldown_seconds,
    parse_task_type,
)

logger = logging.getLogger("snowluma")


class SectMixin:
    async def refresh_task(self) -> str:
        """刷新任务直至返回新任务详情，正常刷新之间至少间隔 60 秒。

        间隔需覆盖 NapCat 消息延迟（本地发送到服务器收到的 2~3 秒），
        否则到点重发仍会「时间还没到」；冷却重试同样加缓冲。
        """
        command = "宗门任务刷新"
        interval = 65.0
        last_sent = self._last_command_sent_at.get(command)
        if last_sent is not None:
            elapsed = asyncio.get_running_loop().time() - last_sent
            if elapsed < interval:
                wait_seconds = interval - elapsed
                logger.info(
                    "宗门任务刷新未到发送间隔，等待 %.0f 秒后重发",
                    wait_seconds,
                )
                await asyncio.sleep(wait_seconds)

        while True:
            self._last_command_sent_at[command] = asyncio.get_running_loop().time()
            r = await self.cmd(command)
            if "时间还没到" not in r:
                return r

            cooldown = parse_cooldown_seconds(r)
            wait_seconds = cooldown + 5
            logger.info(
                "刷新冷却中，剩余 %d 秒，等待 %.0f 秒后重发",
                cooldown,
                wait_seconds,
            )
            await asyncio.sleep(wait_seconds)

    async def do_sect_tasks(self, st: DailyStatus):
        state = st.state
        for i in range(st.sect_left):
            logger.info("—— 宗门任务 第 %d/%d 轮 ——", i + 1, st.sect_left)
            r = await self.cmd("宗门任务接取")
            if "已完成4次" in r:
                logger.info("宗门任务次数已用尽")
                return
            fail = 0
            while True:
                task = parse_task_type(r)
                if task is None:
                    logger.warning("无法识别任务详情，原样记录：%s", r[:100])
                    r = await self.refresh_task()
                    continue
                if task not in ("除魔令", "宗门密令"):
                    logger.info("刷出「%s」，刷新跳过", task)
                    r = await self.refresh_task()
                    continue
                logger.info("刷出「%s」，执行完成", task)
                res = await self.cmd("宗门任务完成")
                if "恭喜道友完成宗门任务" in res:
                    logger.info("宗门任务完成 ✔")
                    break
                if "已完成4次" in res:
                    logger.info("宗门任务次数已用尽")
                    return
                if "状态欠佳" in res:
                    fail += 1
                    if fail >= 4:
                        logger.error("状态恢复连续 4 次失败，跳过本轮宗门任务，转人工检查")
                        return
                    if fail == 3:
                        logger.warning("重试仍状态欠佳，等待 5 分钟（闭关被动回满）")
                        await asyncio.sleep(300)
                    logger.info("状态欠佳（不扣次数），执行恢复流程（第 %d 次）", fail)
                    state = await self.recover(state)
                    continue
                logger.error("「宗门任务完成」返回未知结果：%s", res[:100])
                return
