# -*- coding: utf-8 -*-
"""消息接收：群消息路由、管理员指令、验证码与离线储存提醒处理。"""

import asyncio
import logging
from ..captcha import CaptchaError, extract_challenge
from ..parsers import (
    get_message_text,
)

# 表情验证码特征（小小回复中出现即需人工点击）
CAPTCHA_KEYS = ("请点击图中第", "表情对应的按钮")
# 灵界离线储存即将达到上限时，直接结算并重新开始挖矿。
OFFLINE_STORAGE_ALERT_KEYS = ("灵界离线储存还有", "达到上限")
MINING_COMMAND = "挖灵石"
# 验证码待处理窗口：此期间拦截所有指令发送，等待人工点击
CAPTCHA_BLOCK_SECONDS = 600
# 验证码校验失败后等待此时间再解除拦截、继续原指令流程
CAPTCHA_FAIL_RESUME_SECONDS = 60

logger = logging.getLogger("snowluma")


class MessagingMixin:
    async def _on_message(self, data: dict):
        """过滤 OneBot 群消息并转换为统一文本后交给业务层。"""
        if data.get("post_type") != "message":
            return
        if data.get("message_type") != "group":
            return
        if int(data.get("group_id", 0)) != int(self.cfg["group_id"]):
            logger.debug("忽略其他群消息：group_id=%s", data.get("group_id"))
            return

        message = data.get("message")
        at_me = False
        if isinstance(message, list):
            for segment in message:
                if not isinstance(segment, dict):
                    continue
                if segment.get("type") != "at":
                    continue
                segment_data = segment.get("data") or {}
                if str(segment_data.get("qq", "")) == str(self.cfg["self_qq"]):
                    at_me = True
                    break
        elif isinstance(message, str):
            at_me = f"qq={self.cfg['self_qq']}" in message

        text = get_message_text(data)
        if not at_me and self.cfg.get("self_name"):
            at_me = text.startswith(f"@{self.cfg['self_name']}")

        user_id = data.get("user_id", 0)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "群消息 [user=%s] at_me=%s text=%s",
                user_id,
                at_me,
                text[:120],
            )
        if text or at_me:
            await self._on_group_message(text, user_id, at_me, data)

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
        # SnowLuma 的秘境提醒也会使用「可前往结算」，必须先按任务上下文分流。
        if ("秘境已结束" in text or "秘域已结束" in text or (
                ("秘境" in text or "秘域" in text)
                and "可前往结算" in text)):
            logger.info("收到秘境/秘域结束提醒，交给探索结算通道")
            self.realm_done_q.put_nowait(text)
            return
        if "悬赏令已结束" in text or (
                "悬赏令" in text and "可前往结算" in text):
            logger.info("收到悬赏令结束提醒，交给悬赏结算通道")
            self.bounty_done_q.put_nowait(text)
            return
        # 表情验证码：首次出现时后台尝试 AI 识别和点击；
        # 首次点击未通过而再次出现验证码时，直接判定失败并转人工。
        if any(k in text for k in CAPTCHA_KEYS):
            captcha_pending = not self._captcha_cleared.is_set()
            self._captcha_cleared.clear()
            self.reply_q.put_nowait(text)
            if captcha_pending:
                logger.warning("验证码首次自动验证失败，收到第二次验证码，转人工处理")
                self._spawn(self._notify_captcha(
                    text, "AI自动验证失败，收到第二次验证码"))
            else:
                self._spawn(self._solve_captcha(raw, text))
            return
        # 验证码通过后只解除暂停；原指令流程继续等待实际回复
        if (not self._captcha_cleared.is_set()
                and "奖励" in text and "灵石" in text):
            self._captcha_until = 0.0
            self._last_captcha_notify = None
            self._captcha_cleared.set()
            logger.info("验证码已人工通过（%s），继续等待原指令回复", text.strip()[:40])
            return
        # 验证码校验失败：等待 60 秒后解除拦截，让原指令流程继续等待回复；
        # 游戏不会补发原指令回复，超时后由 cmd 的重发机制恢复流程。
        if (not self._captcha_cleared.is_set()
                and "验证码不正确" in text):
            logger.warning(
                "验证码校验失败，%d 秒后解除拦截并继续流程",
                CAPTCHA_FAIL_RESUME_SECONDS,
            )
            self._spawn(self._resume_after_captcha_failure())
            return
        # 被动事件：离线储存即将到上限时只发送结算指令，不处理挖矿回复。
        if all(key in text for key in OFFLINE_STORAGE_ALERT_KEYS):
            logger.info("收到灵界离线储存上限提醒，发送「%s」", MINING_COMMAND)
            self._spawn(self._send_group_notice(
                MINING_COMMAND, "灵界离线储存结算指令"))
            return
        logger.debug("← 小小回复：%s", text[:120])
        # 按钮点击流程等待原始事件（含 inline_keyboard）时优先交给它，
        # 不再进入文本队列，避免污染其他指令的回复等待
        if self._raw_reply_future is not None and not self._raw_reply_future.done():
            self._raw_reply_future.set_result(raw)
            return
        self.reply_q.put_nowait(text)

    async def _handle_admin_command(self, text: str, user_id) -> bool:
        """处理仅管理员可执行的 @挂机号 控制指令。"""
        command = text.strip()
        if command not in (
            "/开启监控", "/关闭监控",
            "/开启传功提醒", "/关闭传功提醒",
            "/开启双修", "/关闭双修",
        ):
            return False
        admin = self.cfg.get("admin_qq")
        if not admin or str(user_id) != str(admin):
            logger.warning("忽略非管理员的控制指令（user=%s）", user_id)
            return True
        if command in ("/开启监控", "/关闭监控"):
            self._spawn(self._run_market_command(
                command == "/开启监控", user_id))
        elif command in ("/开启双修", "/关闭双修"):
            result = self.set_dual_cultivation_enabled(
                command == "/开启双修")
            self._spawn(self._send_group_notice(
                f"[CQ:at,qq={user_id}] 双修{result}",
                "双修状态通知"))
        else:
            result = self.set_beichuangong_enabled(
                command == "/开启传功提醒")
            self._spawn(self._send_group_notice(
                f"[CQ:at,qq={user_id}] 传功提醒{result}",
                "传功提醒状态通知"))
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

    async def _solve_captcha(self, raw: dict, text: str):
        '''后台处理一次验证码；识别或点击失败时回退到人工通知。'''
        try:
            challenge = extract_challenge(raw)
            # 同一时间只提交一个按钮，避免重复点击和多个验证码事件串扰。
            async with self._captcha_solve_lock:
                result = await asyncio.to_thread(self._captcha_ai.solve, challenge)
                params = self._captcha_ai.click_params(challenge, result)
                action = str(
                    self.cfg.get('captcha_click_action')
                    or 'click_inline_keyboard_button'
                ).strip()
                if not action:
                    raise CaptchaError('未配置 captcha_click_action')
                await self.client.call_api(
                    action,
                    params,
                    timeout=float(self.cfg.get('api_timeout', 15)),
                )
            logger.info(
                '验证码 AI 已提交按钮 %s（置信度 %.3f），等待验证结果',
                result['button_id'],
                result['confidence'],
            )
        except asyncio.CancelledError:
            raise
        except CaptchaError as error:
            logger.warning('验证码 AI 处理失败，转人工：%s', error)
            await self._notify_captcha(text, f"AI识别失败：{error}")
        except Exception as error:
            logger.exception('验证码 AI 点击失败，转人工：%s', error)
            await self._notify_captcha(
                text, f"AI点击异常：{str(error)[:80]}")

    async def _notify_captcha(self, text: str, reason: str):
        """表情验证码：@管理员人工处理并注明提醒原因；10 分钟内不重复通知，但持续拦截指令"""
        now = asyncio.get_event_loop().time()
        self._captcha_until = now + CAPTCHA_BLOCK_SECONDS
        if self._last_captcha_notify is not None and now < self._last_captcha_notify + CAPTCHA_BLOCK_SECONDS:
            logger.warning("验证码仍未人工处理（%s）：%s", reason, text[:60].replace("\n", " "))
            return
        self._last_captcha_notify = now
        logger.error("遇到表情验证码（%s），需人工点击：%s", reason, text[:80].replace("\n", " "))
        admin = self.cfg.get("admin_qq")
        if not admin:
            logger.warning("未配置 admin_qq，无法发送验证码通知")
            return
        self._spawn(self._send_captcha_notice(
            admin,
            f"⚠️ 挂机号触发修仙机器人表情验证码\n"
            f"提醒原因：{reason}\n"
            "请尽快人工使用挂机号点击图中表情对应的按钮完成验证"))

    async def _resume_after_captcha_failure(self):
        """验证码校验失败：等待后解除拦截并复位通知去重，让原流程继续。"""
        await asyncio.sleep(CAPTCHA_FAIL_RESUME_SECONDS)
        self._captcha_until = 0.0
        self._last_captcha_notify = None
        self._captcha_cleared.set()
        logger.info("验证码校验失败恢复完成，继续原指令流程")
