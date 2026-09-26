# -*- coding: utf-8 -*-
"""消息接收：群消息路由、管理员指令与验证码通知。"""

import asyncio
import logging

# 表情验证码特征（小小回复中出现即需人工点击）
CAPTCHA_KEYS = ("请点击图中第", "表情对应的按钮")
# 灵界离线储存即将达到上限时，直接结算并重新开始挖矿。
OFFLINE_STORAGE_ALERT_KEYS = ("灵界离线储存还有", "达到上限")
MINING_COMMAND = "挖灵石"
# 验证码待处理窗口：此期间拦截所有指令发送，等待人工点击
CAPTCHA_BLOCK_SECONDS = 600

logger = logging.getLogger("xiuxian")


class MessagingMixin:
    async def _on_group_message(self, text: str, user_id, at_me: bool, raw: dict = None):
        """处理管理员控制指令及小小 @ 挂机号的回复。"""
        if not at_me:
            logger.debug("非@我消息（user=%s），忽略", user_id)
            return
        if await self._handle_admin_command(text, user_id):
            return
        bot_qq = self.cfg.get("bot_qq")
        if bot_qq and str(user_id) != str(bot_qq):
            logger.debug("@我但发送者=%s 非小小(%s)，忽略", user_id, bot_qq)
            return
        # 被动事件：灵田成熟提醒（不进回复队列，避免干扰指令等待）
        if "灵田已成熟" in text:
            logger.info("收到灵田成熟提醒，安排收取")
            self._spawn(self.collect_farm())
            return
        # 长时任务完成是主动推送，不可交给正在等待普通指令回复的流程处理。
        # 秘境的结束提醒也使用「可前往结算」，必须先按任务上下文分流。
        if "秘境已结束" in text or (
                "秘境" in text and "可前往结算" in text):
            logger.info("收到秘境结束提醒，交给秘境结算通道")
            self.realm_done_q.put_nowait(text)
            return
        if "悬赏令已结束" in text or (
                "悬赏令" in text and "可前往结算" in text):
            logger.info("收到悬赏令结束提醒，交给悬赏结算通道")
            self.bounty_done_q.put_nowait(text)
            return
        # 表情验证码：放入当前回复队列作为暂停标记，并通知管理员人工处理
        if any(k in text for k in CAPTCHA_KEYS):
            self._captcha_cleared.clear()
            await self._notify_captcha(text)
            self.reply_q.put_nowait(text)
            return
        # 验证码通过后只解除暂停；原指令流程继续等待实际回复
        if (not self._captcha_cleared.is_set()
                and "奖励" in text and "灵石" in text):
            self._captcha_until = 0.0
            self._last_captcha_notify = None
            self._captcha_cleared.set()
            logger.info("验证码已人工通过（%s），继续等待原指令回复", text.strip()[:40])
            return
        # 被动事件：离线储存即将到上限时只发送结算指令，不处理挖矿回复。
        if all(key in text for key in OFFLINE_STORAGE_ALERT_KEYS):
            logger.info("收到灵界离线储存上限提醒，发送「%s」", MINING_COMMAND)
            self._spawn(self._send_group_notice(
                MINING_COMMAND, "灵界离线储存结算指令"))
            return
        logger.debug("← 小小回复：%s", text[:120])
        self.reply_q.put_nowait(text)

    async def _handle_admin_command(self, text: str, user_id) -> bool:
        """处理仅管理员可执行的 @挂机号 控制指令。"""
        command = text.strip()
        if command not in ("/开启监控", "/关闭监控"):
            return False
        admin = self.cfg.get("admin_qq")
        if not admin or str(user_id) != str(admin):
            logger.warning("忽略非管理员的坊市监控指令（user=%s）", user_id)
            return True
        enabled = command == "/开启监控"
        self._spawn(self._run_market_command(enabled, user_id))
        return True

    async def _run_market_command(self, enabled: bool, user_id):
        """先发送开关确认，再启动或停止监控，避免首条游戏指令抢在确认前。"""
        async with self._market_control_lock:
            task = self._market_monitor_task
            running = task is not None and not task.done()
            changed = running != enabled
            state = "已开启" if enabled else "已关闭"
            suffix = "" if changed else "（当前已是该状态）"
            await self._send_group_notice(
                f"[CQ:at,qq={user_id}] 坊市监控{state}{suffix}",
                "坊市监控状态通知")
            await self.set_market_monitor(enabled, immediate=enabled)

    async def _notify_captcha(self, text: str):
        """表情验证码：@管理员人工处理；10 分钟内不重复通知，但持续拦截指令"""
        now = asyncio.get_event_loop().time()
        self._captcha_until = now + CAPTCHA_BLOCK_SECONDS
        if self._last_captcha_notify is not None and now < self._last_captcha_notify + CAPTCHA_BLOCK_SECONDS:
            logger.warning("验证码仍未人工处理：%s", text[:60].replace("\n", " "))
            return
        self._last_captcha_notify = now
        logger.error("遇到表情验证码，需人工点击：%s", text[:80].replace("\n", " "))
        admin = self.cfg.get("admin_qq")
        if not admin:
            logger.warning("未配置 admin_qq，无法发送验证码通知")
            return
        self._spawn(self._send_captcha_notice(
            admin,
            "⚠️ 挂机号触发修仙机器人表情验证码，"
            "请尽快人工使用挂机号点击图中表情对应的按钮完成验证"))
