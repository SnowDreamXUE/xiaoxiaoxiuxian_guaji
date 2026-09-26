# -*- coding: utf-8 -*-
"""坊市监控：⭐ 收藏物品巡查与有货提醒。"""

import asyncio
import contextlib
import logging
from datetime import datetime
from ..parsers import (
    parse_market_favorites,
)

# 坊市监控：巡查间隔与活跃时段（0:00–9:00 静默，9:00–24:00 巡查）
MARKET_INTERVAL = 480
MARKET_ACTIVE_START = 9 * 60      # 09:00
MARKET_ACTIVE_END = 24 * 60      # 24:00

logger = logging.getLogger("snowluma")


class MarketMixin:
    async def set_market_monitor(self, enabled: bool, immediate: bool = False) -> bool:
        """切换坊市监控；返回本次是否改变了运行状态。"""
        task = self._market_monitor_task
        running = task is not None and not task.done()
        if enabled:
            if running:
                return False
            self.cfg["market_monitor"] = True
            self._market_monitor_task = self._spawn(
                self.market_monitor_loop(immediate=immediate))
            logger.info("坊市监控已开启")
            return True

        if not running:
            self.cfg["market_monitor"] = False
            return False
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        self._market_monitor_task = None
        self.cfg["market_monitor"] = False
        logger.info("坊市监控已关闭")
        return True

    async def market_monitor_loop(self, immediate: bool = False):
        """每 8 分钟巡查坊市收藏物品（0:00–9:00 静默）。
        手动开启时立即巡查一轮；触发验证码时暂停当前巡查，人工通过后从中断指令继续。"""
        first_check = immediate
        while True:
            now = datetime.now()
            minute_of_day = now.hour * 60 + now.minute
            if first_check or MARKET_ACTIVE_START <= minute_of_day < MARKET_ACTIVE_END:
                try:
                    await self.market_check()
                except Exception:
                    logger.exception("坊市巡查异常")
            first_check = False
            await asyncio.sleep(MARKET_INTERVAL)

    async def market_check(self):
        """巡查一轮：坊市查看装备 → 间隔 5s → 坊市查看技能，
        解析 ⭐ 收藏置顶物品；两页都查完后统一 @管理员提醒有货物品
        提醒规则：连续有货的第 1、3、5…轮提醒，第 2、4…轮不提醒；转为无货后重新计数"""
        async with self.op_lock:
            r_equip = await self.cmd("坊市查看装备")
            await asyncio.sleep(5)  # 两条查看指令间隔 5s
            r_skill = await self.cmd("坊市查看技能")
        favorites = parse_market_favorites(r_equip) + parse_market_favorites(r_skill)
        if not favorites:
            logger.warning("坊市巡查：未识别到任何 ⭐ 收藏物品，请确认游戏内已设置坊市收藏")
            return
        remind = []  # 本轮需提醒的 [(名称, 价格)]
        for name, in_stock, price in favorites:
            if in_stock:
                n = self._market_consecutive.get(name, 0) + 1
                self._market_consecutive[name] = n
                if n % 2 == 1:
                    remind.append((name, price))
                    logger.info("坊市收藏「%s」有货（连续第 %d 轮，本轮提醒）", name, n)
                else:
                    logger.info("坊市收藏「%s」仍有货（连续第 %d 轮，本轮不提醒）", name, n)
            else:
                self._market_consecutive.pop(name, None)
                logger.info("坊市收藏「%s」：无货", name)
        logger.info("坊市巡查完成：收藏 %d 件，有货提醒 %d 件", len(favorites), len(remind))
        if remind:
            await self._notify_market(remind)

    async def _notify_market(self, remind: list):
        """有货通知：@管理员（一次消息列出全部需提醒物品）"""
        admin = self.cfg.get("admin_qq")
        if not admin:
            logger.warning("未配置 admin_qq，无法发送坊市有货通知")
            return
        items_txt = "、".join(f"【{n}】{p}" if p else f"【{n}】" for n, p in remind)
        try:
            await self.client.send_group(
                f"[CQ:at,qq={admin}] ⚠️ 坊市监控：以下收藏物品有货 {items_txt}")
        except Exception as e:
            logger.error("坊市有货通知发送失败：%s", e)
