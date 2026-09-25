# -*- coding: utf-8 -*-
"""挂机机器人：指令收发与各任务流程"""

import asyncio
import contextlib
import logging
import re
from datetime import datetime, timedelta

from .captcha import CaptchaAI, CaptchaError, extract_challenge
from .config import load_dual_partners
from .snowluma import SnowLuma
from .parsers import (
    DailyStatus,
    daily_summary,
    parse_bounty_list,
    parse_cooldown_seconds,
    get_message_text,
    parse_farm,
    parse_daily,
    parse_market_favorites,
    parse_minutes,
    parse_realm_entry,
    parse_task_type,
    parse_youlai,
)

logger = logging.getLogger("snowluma")

# 表情验证码特征（小小回复中出现即需人工点击）
CAPTCHA_KEYS = ("请点击图中第", "表情对应的按钮")
# 灵界离线储存即将达到上限时，直接结算并重新开始挖矿。
OFFLINE_STORAGE_ALERT_KEYS = ("灵界离线储存还有", "达到上限")
MINING_COMMAND = "挖灵石"
# 验证码待处理窗口：此期间拦截所有指令发送，等待人工点击
CAPTCHA_BLOCK_SECONDS = 600

# 重启后恢复进行中的长任务时，结束通知可能在脚本离线期间丢失；超时后尝试直接结算
BOUNTY_RESUME_TIMEOUT = 60 * 60
REALM_RESUME_TIMEOUT = 4 * 60 * 60

# 坊市监控：巡查间隔与活跃时段（0:00–9:00 静默，9:00–24:00 巡查）
MARKET_INTERVAL = 480
MARKET_ACTIVE_START = 9 * 60      # 09:00
MARKET_ACTIVE_END = 24 * 60      # 24:00


class SnowLumaBot:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.client = SnowLuma(cfg, self._on_message)
        self.reply_q: asyncio.Queue[str] = asyncio.Queue()
        # 长时任务的结束推送独立于指令回复队列。等待任务完成时可以释放操作锁，
        # 又不会让其他指令把结束推送误认为自己的回复。
        self.bounty_done_q: asyncio.Queue[str] = asyncio.Queue()
        self.realm_done_q: asyncio.Queue[str] = asyncio.Queue()
        # 串行化所有主动操作（每日流程 / 灵田收取 / 定时游历），
        # 避免并发发送指令导致回复串扰；长时任务的纯等待阶段会临时释放它。
        self.op_lock = asyncio.Lock()
        self._last_command_sent_at: dict[str, float] = {}
        self._bg_tasks = set()
        # 验证码状态：验证码期间暂停新指令，原指令等待人工验证后继续
        self._captcha_until = 0.0
        self._last_captcha_notify = None
        self._captcha_cleared = asyncio.Event()
        self._captcha_cleared.set()
        self._captcha_ai = CaptchaAI(cfg)
        self._captcha_solve_lock = asyncio.Lock()
        # 坊市监控：收藏物品名 → 连续有货轮次（第 1、3、5…轮提醒，第 2、4…轮不提醒）
        self._market_consecutive: dict = {}
        self._market_monitor_task = None
        self._market_control_lock = asyncio.Lock()

    def _spawn(self, coro):
        """启动后台任务并防止被垃圾回收"""
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)
        return t

    async def _send_group_notice(self, text: str, description: str):
        """异步发送通知；不能在 SnowLuma 收消息回调中同步等待 API 回执。"""
        try:
            await self.client.send_group(text)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("%s发送失败：%s", description, e)

    async def _send_captcha_notice(self, admin, text: str):
        """按配置将验证码通知发送到群聊或管理员私聊。"""
        mode = str(self.cfg.get("captcha_notify_mode") or "group").strip().lower()
        try:
            if mode == "private":
                await self.client.send_private(text, admin)
                logger.info("验证码通知已通过私聊发送给管理员 %s", admin)
                return
            if mode != "group":
                logger.warning(
                    "未知 captcha_notify_mode=%r，验证码通知按群聊发送", mode)
            await self.client.send_group(f"[CQ:at,qq={admin}] {text}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("验证码通知发送失败：%s", e)

    # ---------- 消息接收 ----------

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
        # 表情验证码：首次出现时后台尝试 AI 识别和点击；
        # 首次点击未通过而再次出现验证码时，直接判定失败并转人工。
        if any(k in text for k in CAPTCHA_KEYS):
            captcha_pending = not self._captcha_cleared.is_set()
            self._captcha_cleared.clear()
            self.reply_q.put_nowait(text)
            if captcha_pending:
                logger.warning("验证码首次自动验证失败，收到第二次验证码，转人工处理")
                self._spawn(self._notify_captcha(text))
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
            await self._notify_captcha(text)
        except Exception as error:
            logger.exception('验证码 AI 点击失败，转人工：%s', error)
            await self._notify_captcha(text)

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

    async def wait_reply(self, keywords=None, timeout: float = None):
        """等待小小的下一条回复；人工处理验证码期间暂停超时计时"""
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError
            text = await asyncio.wait_for(self.reply_q.get(), remaining)
            if any(k in text for k in CAPTCHA_KEYS):
                # 人工验证耗时不计入原指令超时；通过后重新等待完整超时时间
                await asyncio.wait_for(
                    self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)
                deadline = asyncio.get_event_loop().time() + timeout
                continue
            if not keywords or any(k in text for k in keywords):
                return text
            logger.debug("跳过无关回复：%s", text[:60])

    async def cmd(self, text: str, timeout: float = None):
        """发送指令并等待回复（超时自动重发一次，仍超时则告警）"""
        # 验证码待处理期间等待人工完成，避免继续发送触发更多验证
        if not self._captcha_cleared.is_set():
            await self._captcha_cleared.wait()
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        # 排空等待期间的旧回复，避免串扰
        while not self.reply_q.empty():
            self.reply_q.get_nowait()
        for attempt in (1, 2):
            await self.client.send_group(text)
            try:
                return await self.wait_reply(timeout=timeout)
            except asyncio.TimeoutError:
                logger.warning("发送「%s」后 %.0f 秒未收到回复（第 %d 次）",
                               text, timeout, attempt)
        raise TimeoutError(f"指令「{text}」两次均未收到回复，请人工检查")

    @staticmethod
    def _drain_queue(queue: asyncio.Queue[str]):
        """清除上一轮超时后迟到的结束推送。"""
        while not queue.empty():
            queue.get_nowait()

    async def wait_task_completion(
            self, queue: asyncio.Queue[str], timeout: float) -> str:
        """等待长时任务的专用结束推送，等待期间释放并在返回前重新取得操作锁。

        调用方必须已持有 ``op_lock``。这样普通指令仍逐条串行，而灵田收取和
        坊市巡查可以在悬赏令或秘境的实际等待时间内完成。
        """
        self.op_lock.release()
        try:
            return await asyncio.wait_for(queue.get(), timeout)
        finally:
            # 即使超时或协程取消，也必须恢复外层流程持有锁的约定。
            await self.op_lock.acquire()

    # ---------- 状态恢复（状态欠佳） ----------

    async def recover(self, state: str) -> str:
        """状态欠佳恢复：出关回满 → 重新闭关 → 立即重试。
        返回恢复后的角色状态。"""
        if state == "闭关中":
            await self.cmd("出关")
            await self.cmd("闭关")
            return "闭关中"
        if state == "宗门闭关中":
            await self.cmd("宗门出关")
            await self.cmd("宗门闭关")
            return "宗门闭关中"
        # 空闲中：闭关 → 出关（出关结算回满）
        await self.cmd("闭关")
        await self.cmd("出关")
        return "空闲中"

    # ---------- 宗门任务 ----------

    async def refresh_task(self) -> str:
        """刷新任务直至返回新任务详情，正常刷新之间至少间隔 60 秒。"""
        command = "宗门任务刷新"
        interval = 61.0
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
            wait_seconds = cooldown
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

    # ---------- 悬赏令 ----------

    async def do_bounties(self, st: DailyStatus):
        if st.bounty_left <= 0:
            return
        state = st.state
        for i in range(st.bounty_left):
            logger.info("—— 悬赏令 第 %d/%d 轮 ——", i + 1, st.bounty_left)
            # 前置：必须非闭关状态
            if state == "闭关中":
                await self.cmd("出关")
                state = "空闲中"
            elif state == "宗门闭关中":
                await self.cmd("宗门出关")
                state = "空闲中"
            r = await self.cmd("悬赏令刷新")
            if "次数已用尽" in r:
                logger.info("悬赏令刷新次数已用尽")
                return
            if "宗门闭关室中" in r:
                logger.warning("仍在宗门闭关中，尝试宗门出关后重刷")
                await self.cmd("宗门出关")
                state = "空闲中"
                r = await self.cmd("悬赏令刷新")
            tasks = parse_bounty_list(r)
            if not tasks:
                logger.error("悬赏令列表解析失败，原样记录：%s", r[:150])
                return
            # 策略：成功率最高优先；相同则基础修为奖励最大
            best = max(tasks, key=lambda t: (t.rate, t.reward))
            logger.info("悬赏任务：[%s]，选择 悬赏%d（成功率 %d%%，奖励 %d 修为）",
                        ", ".join(f"{t.idx}:{t.rate}%/{t.reward}" for t in tasks),
                        best.idx, best.rate, best.reward)
            self._drain_queue(self.bounty_done_q)
            res = await self.cmd(f"悬赏令接取{best.idx}")
            if "悬赏令接取成功" not in res:
                logger.error("悬赏令接取失败，原样记录：%s", res[:150])
                return
            minutes = parse_minutes(res) or 10.0
            logger.info("接取成功，预计 %.1f 分钟，等待结束提醒", minutes)
            try:
                await self.wait_task_completion(
                    self.bounty_done_q, timeout=minutes * 60 + 120)
            except asyncio.TimeoutError:
                logger.warning("超时未收到结束提醒，尝试直接结算")
            await self._settle_bounty()
            state = "空闲中"

    async def _settle_bounty(self):
        """执行悬赏令结算并记录结果。"""
        r = await self.cmd("悬赏令结算")
        if "任务达成" in r or "悬赏令结算成功" in r:
            m = re.search(r"增加修为[：:]?\s*(\d+)", r)
            logger.info("悬赏令结算完成 ✔ 增加修为 %s", m.group(1) if m else "?")
        else:
            logger.error("悬赏令结算异常（可能任务失败），原样记录：%s", r[:150])

    async def _restore_default_state_if_complete(
            self, task_name: str, status: DailyStatus = None):
        """全部完成且空闲时恢复配置的默认状态。"""
        if status is None:
            r = await self.cmd("日常")
            status = parse_daily(r)
            logger.info("%s结算后复核：%s", task_name, daily_summary(status))
        else:
            logger.info("%s已确认日常状态：%s", task_name, daily_summary(status))

        if not status.daily_complete:
            logger.warning(
                "%s仍有未完成日常，不恢复默认状态：%s",
                task_name,
                daily_summary(status),
            )
            return
        if status.state != "空闲中":
            logger.info(
                "%s当前状态为 %s，不执行默认状态恢复",
                task_name,
                status.state,
            )
            return

        default_state = str(self.cfg.get("default_state") or "闭关")
        await self.cmd(default_state)
        logger.info("%s已恢复默认状态：%s", task_name, default_state)

    async def _resume_active_bounty(self):
        """重启恢复进行中的悬赏令：等待结束通知后结算。"""
        logger.warning("检测到悬赏令进行中，恢复等待结束通知")
        try:
            await self.wait_task_completion(
                self.bounty_done_q, timeout=BOUNTY_RESUME_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("恢复悬赏令等待超时，尝试直接结算")
        await self._settle_bounty()
        await self._restore_default_state_if_complete("悬赏令")
        logger.info("重启恢复悬赏令处理完成")

    # ---------- 冷却类任务：灵田收取 / 游历感悟 ----------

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

    # ---------- 双修（每日 10:00，按名单依次执行） ----------

    async def run_dual_cultivation(self):
        """按双修名单依次发送「双修 道号」。

        - 「道友今天双修次数已经到达上限」：自身次数用尽，忽略名单剩余次数直接停止；
        - 「对方今天双修次数已经到达上限」：切换名单下一位，名单遍历完停止；
        - 其余回复视为一次正常双修，记录日志后继续。
        """
        if not self.cfg.get("dual_cultivation", False):
            logger.debug("双修功能未开启（dual_cultivation=false），跳过")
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

    # ---------- 秘境探索（每日 12:30 刷新，12:31 触发） ----------

    @staticmethod
    def _realm_refresh_passed() -> bool:
        now = datetime.now()
        return now.hour * 60 + now.minute >= 12 * 60 + 31

    async def _maybe_explore_secret_realm(
            self, st: DailyStatus, original_state: str):
        """根据已有日常结果，在刷新后补做当天尚未探索的秘境。"""
        if st.realm_done or not self._realm_refresh_passed():
            return
        logger.warning("今日秘境未探索，立即补做")
        await self._explore_secret_realm(st, original_state)

    async def explore_secret_realm(self):
        """秘境探索入口（指令阶段串行，探索等待阶段让出操作锁）"""
        async with self.op_lock:
            r = await self.cmd("日常")
            st = parse_daily(r)
            if st.bounty_in_progress:
                await self._resume_active_bounty()
            elif st.realm_in_progress:
                await self._resume_active_secret_realm()
            elif st.realm_done:
                logger.info("今日秘境已探索，跳过重复探索")
            else:
                await self._explore_secret_realm(st)

    async def _explore_secret_realm(
            self, status: DailyStatus = None, original_state: str = None):
        """秘境探索：进入和结算需持有 op_lock，等待结束提醒时临时释放。"""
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
        """重启恢复进行中的秘境：等待结束通知后结算。"""
        logger.warning("检测到秘境探索进行中，恢复等待结束通知")
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=REALM_RESUME_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("恢复秘境等待超时，尝试直接结算")
        r = await self.cmd("秘境结算")
        logger.info("重启恢复秘境结算：%s", r[:100])
        await self._restore_default_state_if_complete("秘境")
        logger.info("重启恢复秘境处理完成")

    async def _restore_seclusion(self, original_state: str):
        """按原状态恢复闭关"""
        if original_state == "闭关中":
            await self.cmd("闭关")
            logger.info("已恢复闭关")
        elif original_state == "宗门闭关中":
            await self.cmd("宗门闭关")
            logger.info("已恢复宗门闭关")

    async def nightly_check(self):
        """每晚 22:00 查询日常，发现遗漏则立即补做；全部完成则群内提示"""
        async with self.op_lock:
            logger.info("========== 晚间查漏开始 ==========")
            r = await self.cmd("日常")
            st = parse_daily(r)
            logger.info("晚间状态：%s", daily_summary(st))
            if st.bounty_in_progress:
                await self._resume_active_bounty()
                return
            if st.realm_in_progress:
                await self._resume_active_secret_realm()
                return
            four_done = (st.signed and st.pill_done
                         and st.sect_left == 0 and st.bounty_left == 0)
            if four_done and st.realm_done:
                logger.info("晚间查漏：无遗漏")
                await self.client.send_group("今日日常任务已全部完成")
                return
            if not four_done:
                logger.warning("晚间查漏：四项日常有遗漏，补做中…")
                await self._run_daily_flow()
                return
            if not st.realm_done:
                logger.warning("晚间查漏：秘境未探索，补做中…")
                await self._explore_secret_realm(st)

    # ---------- 坊市监控 ----------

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

    # ---------- 主流程 ----------

    async def daily(self) -> DailyStatus:
        """查询一次日常状态。"""
        return parse_daily(await self.cmd("日常"))

    async def run_daily(self):
        async with self.op_lock:
            await self._run_daily_flow()

    async def _run_daily_flow(self):
        logger.info("========== 每日流程开始 ==========")
        r = await self.cmd("日常")
        daily_text = r
        st = parse_daily(r)
        logger.info("当前状态：%s", daily_summary(st))
        original_state = st.state

        # 重启恢复：进行中的悬赏令/秘境优先等待结束并结算，不能重新接取或探索
        if st.bounty_in_progress:
            await self._resume_active_bounty()
            return
        if st.realm_in_progress:
            await self._resume_active_secret_realm()
            return

        # 四项日常均已完成：群内提示后仅处理冷却类任务（游历/灵田）
        if st.signed and st.pill_done and st.sect_left == 0 and st.bounty_left == 0:
            logger.info("四项日常均已完成，无需执行")
            await self.client.send_group("当前日常任务均已完成")
            await self.handle_cooldown_tasks(daily_text)
            await self._maybe_explore_secret_realm(st, original_state)
            await self._restore_default_state_if_complete("每日流程", st)
            return

        # 1. 修仙签到
        if not st.signed:
            r = await self.cmd("修仙签到")
            if "签到成功" in r or "今日已签" in r:
                logger.info("修仙签到 ✔")
            else:
                logger.warning("签到返回异常：%s", r[:100])
        else:
            logger.info("修仙签到：已完成，跳过")

        # 2. 宗门丹药领取
        if not st.pill_done:
            # 此指令的回复有时不 @ 触发者；不接收无定向消息，以免把群友的
            # 回执混入当前流程，统一由收尾的「日常」查询确认领取结果。
            await self.client.send_group("宗门丹药领取")
            logger.info("宗门丹药领取已发送，等待收尾日常复核确认")
        else:
            logger.info("宗门丹药领取：已完成，跳过")

        # 3. 宗门任务
        if st.sect_left > 0:
            await self.do_sect_tasks(st)
        else:
            logger.info("宗门任务：已完成，跳过")

        # 4. 悬赏令
        if st.bounty_left > 0:
            await self.do_bounties(st)
        else:
            logger.info("悬赏令：已完成，跳过")

        # 5. 冷却类：游历感悟 + 灵田收取
        await self.handle_cooldown_tasks(daily_text)

        # 收尾：复核 + 恢复原闭关状态
        r = await self.cmd("日常")
        st2 = parse_daily(r)
        logger.info("复核：%s", daily_summary(st2))
        need_realm = not st2.realm_done and self._realm_refresh_passed()
        if need_realm:
            await self._explore_secret_realm(st2, original_state)
        elif st2.state == "空闲中":
            if original_state == "宗门闭关中":
                await self.cmd("宗门闭关")
            else:
                await self.cmd("闭关")
            logger.info("已恢复闭关状态：%s", "宗门闭关" if original_state == "宗门闭关中" else "闭关")
        if st2.signed and st2.pill_done and st2.sect_left == 0 and st2.bounty_left == 0:
            logger.info("========== 今日任务全部完成 ==========")
        else:
            logger.warning("复核存在未完成项，请人工检查：%s", daily_summary(st2))

