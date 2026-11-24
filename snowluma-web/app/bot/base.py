# -*- coding: utf-8 -*-
"""机器人基础：共享状态、后台任务、通知发送与指令收发。"""

import asyncio
import logging
from ..snowluma import SnowLuma
from ..captcha import CaptchaAI
from ..parsers import (
    DailyStatus,
    daily_summary,
    parse_daily,
)
from .messaging import CAPTCHA_BLOCK_SECONDS, CAPTCHA_KEYS

logger = logging.getLogger("snowluma")


class BaseMixin:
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
        # 秘域选区等按钮点击流程：等待回复的原始事件（含 inline_keyboard）
        self._raw_reply_future: asyncio.Future = None
        # 秘域流程跨越 60 分钟等待，op_lock 会临时释放，需独立标志防止重入
        self._secret_realm_active = False
        # 已消费的秘域地图面板标识，防止同一张面板被多个消费者使用
        self._claimed_domain_panel_ids: set = set()
        # 手动「探索秘域」触发者（{user_id, until}），仅用于接管反馈
        self._domain_trigger_hint: dict = None
        self._last_command_sent_at: dict[str, float] = {}
        self._bg_tasks = set()
        # 验证码状态：验证码期间暂停新指令，原指令等待人工验证后继续
        self._captcha_until = 0.0
        self._last_captcha_notify = None
        self._captcha_cleared = asyncio.Event()
        self._captcha_cleared.set()
        self._captcha_ai = CaptchaAI(cfg)
        self._captcha_solve_lock = asyncio.Lock()
        # 验证码人工处理超时看门狗：超过 10 分钟自动放弃并恢复流程
        self._captcha_expire_task = None
        # 坊市监控：收藏物品名 → 连续有货轮次（第 1、3、5…轮提醒，第 2、4…轮不提醒）
        self._market_consecutive: dict = {}
        self._market_monitor_task = None
        self._market_control_lock = asyncio.Lock()
        # 被传功提醒：master_qq 已配置时默认开启，可由管理员指令运行时开关
        self._beichuangong_enabled = bool(cfg.get("master_qq"))
        # 双修：默认取配置 dual_cultivation，可由管理员指令运行时开关
        self._dual_cultivation_enabled = bool(cfg.get("dual_cultivation"))
        # 药材自动上架：管理员「/药材」触发，运行中防止重复触发
        self._herb_listing_active = False
        # 配置服务注入：名单/自定义指令从数据库读取，热更新由 runtime 通知
        self._dual_partners = list(cfg.get("_dual_partners") or [])
        self._custom_entries = list(cfg.get("_custom_commands") or [])
        self._custom_wake = asyncio.Event()
        # 自动赠送灵石：接收码缓存 {qq: (uuid, amount, expires_at)}、
        # 待处理请求 {qq: expires_at}、进行中的赠送流程状态
        self._gift_codes: dict = {}
        self._gift_pending: dict = {}
        self._gift_active: dict = None

    # ---------- 配置服务注入 ----------

    def get_dual_partners(self) -> list:
        """双修名单 [(道号, 次数)]；由 runtime 在配置变更时刷新。"""
        return self._dual_partners

    def get_custom_commands(self) -> list:
        """通用指令配置（已校验的 dict 列表）；runtime 刷新。"""
        return self._custom_entries

    def update_injected_config(self, cfg: dict) -> None:
        """配置热更新：刷新名单/指令缓存并唤醒通用指令循环。"""
        self._dual_partners = list(cfg.get("_dual_partners") or [])
        self._custom_entries = list(cfg.get("_custom_commands") or [])
        self._custom_wake.set()

    async def wait_custom_wake(self, timeout: float) -> None:
        """通用指令循环空闲等待：配置变更事件或超时先到者唤醒。"""
        try:
            await asyncio.wait_for(self._custom_wake.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        self._custom_wake.clear()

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

    async def cmd(self, text: str, timeout: float = None, keywords=None):
        """发送指令并等待回复（超时自动重发一次，仍超时则告警）。

        keywords 指定时只接受包含任一关键字的回复，无关回复继续等待
        （验证码消息仍由全局验证流程处理）。
        """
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
                return await self.wait_reply(keywords=keywords, timeout=timeout)
            except asyncio.TimeoutError:
                logger.warning("发送「%s」后 %.0f 秒未收到回复（第 %d 次）",
                               text, timeout, attempt)
        raise TimeoutError(f"指令「{text}」两次均未收到回复，请人工检查")

    def _push_raw_reply(self, raw: dict):
        """将原始消息事件交给等待中的 wait_raw_reply 调用方（如有）。"""
        future = self._raw_reply_future
        if future is not None and not future.done():
            future.set_result(raw)

    def _arm_raw_reply(self) -> asyncio.Future:
        """预挂原始消息等待（按钮点击流程专用）。

        在点击按钮前挂起等待，点击后游戏回复即使抢先到达（早于
        wait_raw_reply 调用）也能被捕获，避免落入文本队列丢失按钮数据。
        """
        future = asyncio.get_event_loop().create_future()
        self._raw_reply_future = future
        return future

    def _disarm_raw_reply(self, future: asyncio.Future):
        """遗弃预挂的等待：中断场景下解除挂起，让后续流程走全新等待。"""
        if self._raw_reply_future is future:
            self._raw_reply_future = None

    async def wait_raw_reply(self, timeout: float = None) -> dict:
        """等待小小下一条回复的原始事件（含 inline_keyboard 按钮数据）。

        被捕获的消息不再进入文本回复队列；验证码等被动消息不受影响。
        同一时间只支持一个等待者（操作锁保证流程串行）。
        """
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        self._raw_reply_future = asyncio.get_event_loop().create_future()
        try:
            return await asyncio.wait_for(self._raw_reply_future, timeout)
        finally:
            self._raw_reply_future = None

    async def cmd_raw(self, text: str, timeout: float = None) -> dict:
        """发送指令并等待回复的原始事件（供按钮点击流程使用）。"""
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        for attempt in (1, 2):
            # 验证码待处理期间等待人工/AI 完成，避免继续发送触发更多验证
            if not self._captcha_cleared.is_set():
                await asyncio.wait_for(
                    self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)
            # 先挂等待器再发送，避免面板先到、future 后挂时丢按钮数据
            future = self._arm_raw_reply()
            try:
                await self.client.send_group(text)
                reply = await asyncio.wait_for(future, timeout)
            except asyncio.TimeoutError:
                self._disarm_raw_reply(future)
                if not self._captcha_cleared.is_set():
                    # 等待期间触发验证码：等通过后重发一次
                    await asyncio.wait_for(
                        self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)
                logger.warning("发送「%s」后 %.0f 秒未收到回复（第 %d 次）",
                               text, timeout, attempt)
                continue
            except BaseException:
                self._disarm_raw_reply(future)
                raise
            self._disarm_raw_reply(future)
            return reply
        raise TimeoutError(f"指令「{text}」两次均未收到回复，请人工检查")

    def _claim_domain_panel(self, panel_id) -> bool:
        """登记面板标识；已登记说明该面板被消费过，返回 False。"""
        key = str(panel_id) if panel_id is not None else ""
        if not key:
            return True
        if key in self._claimed_domain_panel_ids:
            return False
        self._claimed_domain_panel_ids.add(key)
        return True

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
