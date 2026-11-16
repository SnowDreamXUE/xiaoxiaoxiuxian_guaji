# -*- coding: utf-8 -*-
"""药材上架：解析药材背包，按平均价格逐个上架坊市。"""

import asyncio
import logging

from ..parsers import parse_herb_backpack

# 上架成功回复特征
HERB_LIST_SUCCESS_KEY = "物品成功上架坊市"
# 收到上架成功回复后等待该秒数再发送下一条
HERB_LIST_INTERVAL_SECONDS = 3

logger = logging.getLogger("snowluma")


class HerbMixin:
    async def _list_herb(self, name: str, qty: int):
        """上架单个药材：只发送一次指令，收到任意回复即判定结果。

        回复含「物品成功上架坊市」视为成功；其他回复（如
        「道友的物品数量不足！」）视为失败，不重发，避免同一
        药材被重复上架。返回 (是否成功, 回复文本)。
        """
        # 排空旧回复，避免上一条指令的迟到回复串扰
        while not self.reply_q.empty():
            self.reply_q.get_nowait()
        await self.client.send_group(f"确认坊市上架 {name} 平均价格 {qty}")
        try:
            reply = await self.wait_reply(
                timeout=float(self.cfg.get("reply_timeout", 60)))
        except asyncio.TimeoutError:
            return False, None
        return HERB_LIST_SUCCESS_KEY in reply, reply

    async def run_herb_listing(self):
        """药材背包全量上架：发送「药材背包」解析当前页药材，逐个发送
        「确认坊市上架 名称 平均价格 数量」；收到上架成功回复后等待 3s
        再发下一条，失败的药材不再重试。当前页全部处理后重新发送
        「药材背包」获取剩余药材继续上架，背包显示为空即上架完成。
        过程中触发验证码时由全局验证流程暂停并在通过后继续。"""
        listed_total = 0
        failed_names = set()
        error = None
        try:
            while True:
                r = await self.cmd("药材背包")
                # 游戏回复可能重复整页药材列表，按名称去重，
                # 避免同一药材在一轮内被上架两次（第二次必然数量不足）
                seen = set()
                herbs = []
                for name, qty in parse_herb_backpack(r):
                    if name in failed_names or name in seen:
                        continue
                    seen.add(name)
                    herbs.append((name, qty))
                if not herbs:
                    break
                logger.info("药材背包当前页解析到 %d 种药材，开始逐个上架", len(herbs))
                success_count = 0
                for name, qty in herbs:
                    ok, reply = await self._list_herb(name, qty)
                    if not ok:
                        failed_names.add(name)
                        reason = reply.strip()[:60] if reply else "未收到回复"
                        logger.warning("药材「%s」上架失败（%s），不再重试", name, reason)
                        continue
                    success_count += 1
                    listed_total += qty
                    logger.info("药材「%s」已上架坊市（数量 %d）", name, qty)
                    await asyncio.sleep(HERB_LIST_INTERVAL_SECONDS)
                if success_count == 0:
                    logger.warning(
                        "药材上架：本轮 %d 种药材均未成功，停止流程", len(herbs))
                    break
        except asyncio.CancelledError:
            self._herb_listing_active = False
            raise
        except Exception as e:
            error = e
            logger.exception("药材上架流程异常中止")
        finally:
            self._herb_listing_active = False
        if error is None:
            notice = f"药材背包上架完成，共上架 {listed_total} 个药材"
            if failed_names:
                notice += f"；{len(failed_names)} 种药材上架失败：{'、'.join(sorted(failed_names))}"
        else:
            notice = (
                f"药材上架流程异常中止：{str(error)[:80]}"
                f"（本轮已上架 {listed_total} 个）"
            )
        logger.info(notice)
        await self._send_group_notice(notice, "药材上架通知")
