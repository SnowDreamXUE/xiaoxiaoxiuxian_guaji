# -*- coding: utf-8 -*-
"""消息接收：群消息路由、管理员指令、验证码与离线储存提醒处理。"""

import asyncio
import logging
import re
import time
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
# 秘域地图面板特征与有效期：过期面板不接管，避免重连补推触发新流程
DOMAIN_PANEL_MARKER = "【秘域探险"
DOMAIN_PANEL_MAX_AGE_SECONDS = 120
# 手动触发提示保留时长，仅用于接管反馈时 @ 触发者
DOMAIN_TRIGGER_HINT_SECONDS = 60
DOMAIN_TRIGGER_TEXT = "探索秘域"
# 自动赠送灵石：名单玩家 @挂机号 发送「接收码」时自动向其赠送满上限灵石
GIFT_TRIGGER_TEXT = "接收码"
GIFT_CODE_TTL_SECONDS = 600       # 接收码缓存有效期
GIFT_PENDING_SECONDS = 60         # 等待小小回复接收码的时间窗口
GIFT_STAGE_TIMEOUT_SECONDS = 120  # 等待确认面板/结算回执的最长时间
GIFT_CODE_RE = re.compile(
    r"您的接收码为：([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
# 满上限数量藏在 markdown 按钮指令中（URL 编码后的「赠送灵石」）
GIFT_AMOUNT_RE = re.compile(
    r"command=%E8%B5%A0%E9%80%81%E7%81%B5%E7%9F%B3([0-9a-f-]+)%20(\d+)")
GIFT_AMOUNT_FALLBACK_RE = re.compile(r"今日您还可收\s*([\d.]+)\s*万灵石")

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
        # 灵石赠送相关消息（接收码回复/确认面板/结算回执）优先识别；
        # 命中即消费，避免污染回复队列。接收码回复不消费（@玩家，本就会被忽略）
        if self._handle_gift_events(text, user_id, data):
            return
        self._remember_domain_trigger(text, user_id, data)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "群消息 [user=%s] at_me=%s text=%s",
                user_id,
                at_me,
                text[:120],
            )
        if text or at_me:
            await self._on_group_message(text, user_id, at_me, data)

    def _is_self_message(self, raw: dict) -> bool:
        """判断事件是否由挂机号自己发送（兼容 message_sent 与 message 两种形态）。"""
        if raw.get("post_type") == "message_sent":
            return True
        self_id = raw.get("self_id")
        sender = raw.get("sender") or {}
        for value in (raw.get("user_id"), sender.get("user_id")):
            if value is None:
                continue
            if str(value) == str(self.cfg.get("self_qq")):
                return True
            if self_id is not None and str(value) == str(self_id):
                return True
        return False

    def _remember_domain_trigger(self, text: str, user_id, raw: dict):
        """记录「探索秘域」的人类触发者，仅用于接管失败/成功时 @ 提示。"""
        if not self.cfg.get("manual_secret_realm", True):
            return
        if text.strip() != DOMAIN_TRIGGER_TEXT:
            return
        if self._is_self_message(raw):
            return
        bot_qq = self.cfg.get("bot_qq")
        if bot_qq and str(user_id) == str(bot_qq):
            return
        self._domain_trigger_hint = {
            "user_id": user_id,
            "until": asyncio.get_running_loop().time()
            + DOMAIN_TRIGGER_HINT_SECONDS,
        }
        logger.debug("记录秘域触发者：user=%s", user_id)

    def _domain_trigger_user(self):
        hint = getattr(self, "_domain_trigger_hint", None)
        if not hint:
            return None
        if asyncio.get_running_loop().time() > hint["until"]:
            self._domain_trigger_hint = None
            return None
        return hint["user_id"]

    def _domain_notice(self, text: str):
        """向触发者发送一句简短反馈；无人类触发者或关闭提示时静默。"""
        if not self.cfg.get("manual_secret_realm_notice", True):
            return
        user = self._domain_trigger_user()
        if not user:
            return
        self._domain_trigger_hint = None
        self._spawn(self._send_group_notice(
            f"[CQ:at,qq={user}] {text}", "秘域接管通知"))

    def _is_domain_map_panel(self, raw: dict, text: str) -> bool:
        """识别小小返回的秘域地图面板（非路线/备药面板）。"""
        if DOMAIN_PANEL_MARKER not in text:
            return False
        if not self._flat_buttons(raw):
            return False
        if raw.get("post_type") != "message":
            return False
        if raw.get("message_type") != "group":
            return False
        if int(raw.get("group_id", 0)) != int(self.cfg["group_id"]):
            return False
        bot_qq = self.cfg.get("bot_qq")
        if not bot_qq or str(raw.get("user_id")) != str(bot_qq):
            return False
        return True

    @staticmethod
    def _domain_panel_key(raw: dict) -> str:
        for key in ("message_id", "message_seq"):
            value = raw.get(key)
            if value not in (None, ""):
                return str(value)
        return ""

    @staticmethod
    def _domain_panel_age(raw: dict) -> float:
        sent_at = raw.get("time")
        if sent_at is None:
            return 0.0
        try:
            return max(0.0, time.time() - float(sent_at))
        except (TypeError, ValueError):
            return 0.0

    def _maybe_takeover_domain_panel(self, text: str, raw: dict) -> bool:
        """空闲时接管秘域地图面板；无论是否接管都吞掉面板，避免污染回复队列。"""
        if not self.cfg.get("manual_secret_realm", True):
            return False
        if not self._is_domain_map_panel(raw, text):
            return False
        key = self._domain_panel_key(raw)
        if not key:
            logger.warning("秘域地图面板缺少 message_id/message_seq，忽略接管")
            self._domain_notice("秘域接管失败，请稍后重试")
            return True
        if self._domain_panel_age(raw) > DOMAIN_PANEL_MAX_AGE_SECONDS:
            logger.warning("秘域地图面板已过期，忽略接管：message_id=%s", key)
            self._domain_notice("秘域地图已过期，未接管")
            return True
        if self._secret_realm_active or self.op_lock.locked():
            logger.info("秘域地图面板到达但已有流程/任务执行，丢弃：%s", key)
            self._domain_notice("秘域流程正在执行中，未接管")
            return True
        if not self._claim_domain_panel(key):
            logger.info("秘域地图面板已被消费，忽略重复：%s", key)
            return True
        # 同一事件回调内完成占位，避免下一个面板事件插入
        self._secret_realm_active = True
        logger.info("接管秘域地图面板：message_id=%s", key)
        self._domain_notice("已接管本次秘域探索")
        self._spawn(self._run_takeover_domain(raw))
        return True

    async def _on_group_message(self, text: str, user_id, at_me: bool, raw: dict = None):
        """处理管理员控制指令及小小 @ 挂机号的回复。"""
        if not at_me:
            logger.debug("非@我消息（user=%s），忽略", user_id)
            return
        if await self._handle_admin_command(text, user_id):
            return
        # 名单玩家 @挂机号 发送「接收码」：安排自动赠送灵石
        if self._maybe_trigger_auto_gift(text, user_id):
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
            # 验证码 10 分钟后即失效（点击只会返回「不需要验证」），
            # 启动超时看门狗：人工一直未处理时自动放弃并恢复指令流程
            self._arm_captcha_expiry()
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
            self._clear_captcha_state()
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
            if self._is_domain_map_panel(raw, text):
                key = self._domain_panel_key(raw)
                if key and not self._claim_domain_panel(key):
                    logger.info("原始回复面板已被消费，忽略重复：%s", key)
                    return
            self._raw_reply_future.set_result(raw)
            return
        # 空闲时接管小小返回的秘域地图面板；命中后吞掉面板，不进回复队列
        if self._maybe_takeover_domain_panel(text, raw):
            return
        self.reply_q.put_nowait(text)

    async def _handle_admin_command(self, text: str, user_id) -> bool:
        """处理仅管理员可执行的 @挂机号 控制指令。"""
        command = text.strip()
        if command not in (
            "/开启监控", "/关闭监控",
            "/开启传功提醒", "/关闭传功提醒",
            "/开启双修", "/关闭双修",
            "/药材",
        ):
            return False
        admin = self.cfg.get("admin_qq")
        if not admin or str(user_id) != str(admin):
            logger.warning("忽略非管理员的控制指令（user=%s）", user_id)
            return True
        if command in ("/开启监控", "/关闭监控"):
            self._spawn(self._run_market_command(
                command == "/开启监控", user_id))
        elif command == "/药材":
            if self._herb_listing_active:
                self._spawn(self._send_group_notice(
                    f"[CQ:at,qq={user_id}] 药材上架正在执行中，请等待完成",
                    "药材上架状态通知"))
            else:
                self._herb_listing_active = True
                self._spawn(self.run_herb_listing())
                self._spawn(self._send_group_notice(
                    f"[CQ:at,qq={user_id}] 开始自动上架药材背包",
                    "药材上架状态通知"))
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
        """表情验证码：@管理员人工处理并注明提醒原因；10 分钟内不重复通知，但持续拦截指令。

        人工超过 10 分钟未处理时验证码已失效，看门狗会自动放弃并恢复流程。
        """
        now = asyncio.get_event_loop().time()
        self._captcha_until = now + CAPTCHA_BLOCK_SECONDS
        self._arm_captcha_expiry()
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

    def _arm_captcha_expiry(self):
        """启动（或重启）验证码人工处理超时看门狗。"""
        self._cancel_captcha_expiry()
        self._captcha_expire_task = self._spawn(self._expire_pending_captcha())

    def _cancel_captcha_expiry(self):
        task = self._captcha_expire_task
        if task is not None and not task.done():
            task.cancel()
        self._captcha_expire_task = None

    def _clear_captcha_state(self):
        """解除验证码拦截：停止看门狗并复位状态，让原指令流程继续。"""
        self._cancel_captcha_expiry()
        self._captcha_until = 0.0
        self._last_captcha_notify = None
        self._captcha_cleared.set()

    async def _expire_pending_captcha(self):
        """验证码等待人工超过 10 分钟：自动放弃并解除拦截。

        等待期间原指令一直被暂停；超时后验证码已失效（点击只会返回
        「不需要验证」），解除拦截后由 cmd/cmd_raw 的重发机制恢复流程。
        """
        try:
            await asyncio.sleep(CAPTCHA_BLOCK_SECONDS)
        except asyncio.CancelledError:
            raise
        if self._captcha_cleared.is_set():
            return
        logger.warning(
            "验证码等待人工超过 %d 分钟仍未处理，已自动放弃；原指令将重发以恢复流程",
            CAPTCHA_BLOCK_SECONDS // 60,
        )
        self._clear_captcha_state()

    async def _resume_after_captcha_failure(self):
        """验证码校验失败：等待后解除拦截并复位通知去重，让原流程继续。"""
        await asyncio.sleep(CAPTCHA_FAIL_RESUME_SECONDS)
        self._clear_captcha_state()
        logger.info("验证码校验失败恢复完成，继续原指令流程")

    # ---- 自动赠送灵石 ----

    @staticmethod
    def _gift_at_targets(raw: dict) -> list:
        """提取消息 at 段的 QQ 号列表（兼容段列表与 CQ 码字符串两种形态）。"""
        message = raw.get("message")
        if isinstance(message, list):
            targets = []
            for segment in message:
                if isinstance(segment, dict) and segment.get("type") == "at":
                    qq = (segment.get("data") or {}).get("qq")
                    if qq not in (None, ""):
                        targets.append(str(qq))
            return targets
        if isinstance(message, str):
            return re.findall(r"\[CQ:at,qq=(\d+)", message)
        return []

    def _gift_confirm_button(self, raw: dict):
        """在面板按钮中查找「确认」按钮，找不到返回 None。"""
        for button in self._flat_buttons(raw):
            if str(button.get("label", "")).strip() == "确认":
                return button
        return None

    def _handle_gift_events(self, text: str, user_id, raw: dict) -> bool:
        """在通用路由前识别小小与灵石赠送相关的消息。

        返回 True 表示消息已消费，不再进入 _on_group_message，
        避免确认面板/结算回执污染指令回复队列。
        """
        bot_qq = self.cfg.get("bot_qq")
        if not bot_qq or str(user_id) != str(bot_qq):
            return False
        # 接收码回复：小小自动回应任何包含「接收码」的群消息，
        # @ 某玩家并展示其接收码与今日可收灵石上限。无论开关与否都缓存，
        # 名单玩家稍后发送「接收码」时可直接使用新鲜缓存
        match = GIFT_CODE_RE.search(text)
        if match:
            code_uuid = match.group(1)
            amount = None
            amount_match = GIFT_AMOUNT_RE.search(text)
            if amount_match:
                code_uuid = amount_match.group(1)
                amount = int(amount_match.group(2))
            else:
                fallback = GIFT_AMOUNT_FALLBACK_RE.search(text)
                if fallback:
                    amount = int(float(fallback.group(1)) * 10000)
            self_qq = self.cfg.get("self_qq")
            targets = [t for t in self._gift_at_targets(raw) if t != str(self_qq)]
            target = targets[0] if targets else ""
            if not target and len(self._gift_pending) == 1:
                target = next(iter(self._gift_pending))
            if target:
                self._gift_codes[target] = (
                    code_uuid, amount, time.time() + GIFT_CODE_TTL_SECONDS)
                logger.debug("缓存接收码：player=%s amount=%s", target, amount)
                expiry = self._gift_pending.pop(target, None)
                if expiry is not None:
                    if expiry < time.time():
                        logger.info("玩家 %s 的赠送请求已超时，忽略本次接收码", target)
                    elif not amount:
                        logger.error("接收码回复未解析到可赠送数量，放弃赠送：%s",
                                     text[:80].replace("\n", " "))
                    else:
                        self._spawn(self._run_auto_gift(target, code_uuid, amount))
            return False
        active = self._gift_active
        if active is None:
            return False
        # 玩家在面板上点了「拒绝」：小小 @玩家 提示成功拒绝，赠送终止
        if "成功拒绝" in text:
            active["reject"].set()
            return False
        # 接收码无效（旧码被新请求作废等）：提前终止等待
        if "请输入有效的接收码" in text:
            active["invalid"].set()
            return True
        # 玩家确认面板（等待玩家操作）：无需处理，吞掉避免污染回复队列
        if "请确认是否要接受" in text:
            return True
        # 玩家已确认：小小 @挂机号 请求最终确认（带「确认」按钮的面板）
        if "请确认是否要赠送" in text:
            if self._gift_confirm_button(raw) is None:
                logger.warning("赠送确认面板未解析到「确认」按钮，忽略：%s",
                               text[:80].replace("\n", " "))
                return False
            active["raw"] = raw
            active["confirm"].set()
            return True
        # 赠送结算回执
        if "共赠送" in text:
            active["settle"] = text
            active["done"].set()
            return True
        return False

    def _maybe_trigger_auto_gift(self, text: str, user_id) -> bool:
        """名单玩家 @挂机号 发送「接收码」时安排自动赠送；命中返回 True。"""
        if text.strip() != GIFT_TRIGGER_TEXT:
            return False
        player = str(user_id)
        whitelist = [str(q) for q in (self.cfg.get("auto_gift_whitelist") or [])]
        if not self.cfg.get("auto_gift_enabled"):
            if player in whitelist:
                logger.info("玩家 %s 请求赠送灵石，但自动赠送开关未开启（config.json）", player)
            return False
        if player not in whitelist:
            logger.info("玩家 %s 请求接收码赠送但不在自动赠送名单中，忽略", player)
            return True
        if self._gift_active is not None:
            logger.info("已有灵石赠送流程进行中，忽略 %s 的请求", player)
            return True
        cached = self._gift_codes.get(player)
        now = time.time()
        if cached and cached[2] > now and cached[1]:
            self._spawn(self._run_auto_gift(player, cached[0], cached[1]))
            return True
        # 暂无缓存的接收码：等待小小对这条「接收码」消息的自动回复
        self._gift_pending[player] = now + GIFT_PENDING_SECONDS
        logger.info("玩家 %s 请求赠送灵石，等待接收码回复（%d 秒内有效）",
                    player, GIFT_PENDING_SECONDS)
        return True

    async def _run_auto_gift(self, player: str, code_uuid: str, amount: int):
        """自动赠送灵石：发指令 → 等玩家确认 → 点击确认 → 等结算回执。"""
        if self._gift_active is not None:
            logger.warning("赠送流程已在进行中，跳过 %s 的赠送", player)
            return
        state = {
            "user_id": player,
            "reject": asyncio.Event(),
            "invalid": asyncio.Event(),
            "confirm": asyncio.Event(),
            "done": asyncio.Event(),
            "raw": None,
            "settle": "",
        }
        self._gift_active = state
        try:
            logger.info("开始自动赠送灵石：player=%s 数量=%s 接收码=%s",
                        player, amount, code_uuid)
            # 验证码待处理期间不发送，避免触发更多验证
            if not self._captcha_cleared.is_set():
                await asyncio.wait_for(
                    self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)
            # 小小对每次「接收码」请求都会生成新码并使旧码失效：
            # 最多等 4 秒取本次请求之后缓存的新码，避免发出已被作废的旧码
            flow_started_at = time.time()
            latest = None
            while time.time() - flow_started_at < 4:
                latest = self._gift_codes.get(player)
                if (latest and latest[2] > time.time()
                        and latest[2] - GIFT_CODE_TTL_SECONDS >= flow_started_at):
                    break
                await asyncio.sleep(0.5)
            if latest and latest[2] > time.time() and latest[1] \
                    and latest[0] != code_uuid:
                logger.info("接收码已更新，改用最新接收码：%s", latest[0])
                code_uuid, amount = latest[0], latest[1]
            # 保证自流程开始至少 2 秒后再发送，避免游戏 bot 未处理完消息
            elapsed = time.time() - flow_started_at
            if elapsed < 2:
                await asyncio.sleep(2 - elapsed)
            async with self.op_lock:
                await self.client.send_group(f"赠送灵石{code_uuid} {amount}")
            # 玩家先在其面板点「确认」，小小随后才发来 @挂机号 的赠送确认面板；
            # 小小提示接收码无效（旧码被作废）时提前终止，让玩家可以立即重试
            confirm_wait = asyncio.ensure_future(state["confirm"].wait())
            invalid_wait = asyncio.ensure_future(state["invalid"].wait())
            done, _ = await asyncio.wait(
                {confirm_wait, invalid_wait},
                timeout=GIFT_STAGE_TIMEOUT_SECONDS,
                return_when=asyncio.FIRST_COMPLETED)
            for fut in (confirm_wait, invalid_wait):
                if fut not in done:
                    fut.cancel()
            if invalid_wait in done:
                logger.warning("小小提示接收码无效（可能已被新请求作废），本次赠送终止")
                return
            if confirm_wait not in done:
                logger.warning("赠送确认面板等待超时（玩家 %s 未确认？），放弃赠送", player)
                return
            if state["reject"].is_set():
                logger.info("玩家 %s 已拒绝赠送，流程终止", player)
                return
            await self._click_inline_button(
                state["raw"], self._gift_confirm_button(state["raw"]))
            logger.info("已点击赠送确认按钮，等待结算回执")
            try:
                await asyncio.wait_for(
                    state["done"].wait(), GIFT_STAGE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                logger.warning("赠送结算回执等待超时，请人工核对灵石是否到账")
                return
            logger.info("灵石赠送完成：player=%s 数量=%s", player, amount)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("自动赠送灵石失败（player=%s）：%s", player, e)
        finally:
            if self._gift_active is state:
                self._gift_active = None
