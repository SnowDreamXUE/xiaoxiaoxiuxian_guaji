"""四项日常任务流程和统一验证码处理。"""

import asyncio
import logging
import re

from .napcat import NapCat
from .parsers import (
    DailyStatus,
    daily_summary,
    parse_bounty_list,
    parse_cooldown_seconds,
    parse_daily,
    parse_minutes,
    parse_task_type,
)

logger = logging.getLogger("xiuxian")

CAPTCHA_KEYS = ("请点击图中第", "表情对应的按钮")
CAPTCHA_BLOCK_SECONDS = 600
BOUNTY_RESUME_TIMEOUT = 60 * 60


class XiuxianBot:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.napcat = NapCat(cfg, self._on_group_message)
        self.reply_q = asyncio.Queue()
        self.bounty_done_q = asyncio.Queue()
        self.op_lock = asyncio.Lock()
        self._captcha_cleared = asyncio.Event()
        self._captcha_cleared.set()
        self._last_captcha_notify = None
        self._background_tasks = set()

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def _send_notice(self, text: str):
        try:
            await self.napcat.send_group(text)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("通知发送失败")

    async def _on_group_message(self, text: str, user_id, at_me: bool, raw=None):
        """只接收指定群、@挂机号且来自小小的回复。"""
        if not at_me:
            return
        bot_qq = self.cfg.get("bot_qq")
        if bot_qq and str(user_id) != str(bot_qq):
            return
        if "悬赏令已结束" in text:
            self.bounty_done_q.put_nowait(text)
            return
        if any(key in text for key in CAPTCHA_KEYS):
            self._captcha_cleared.clear()
            await self._notify_captcha(text)
            self.reply_q.put_nowait(text)
            return
        if not self._captcha_cleared.is_set() and "奖励" in text and "灵石" in text:
            self._captcha_cleared.set()
            self._last_captcha_notify = None
            logger.info("验证码已通过，恢复任务流程")
            return
        self.reply_q.put_nowait(text)

    async def _notify_captcha(self, text: str):
        now = asyncio.get_running_loop().time()
        if (
            self._last_captcha_notify is not None
            and now < self._last_captcha_notify + CAPTCHA_BLOCK_SECONDS
        ):
            return
        self._last_captcha_notify = now
        logger.error("遇到表情验证码，请人工点击：%s", text[:100].replace("\n", " "))
        admin = self.cfg.get("admin_qq")
        if admin:
            self._spawn(self._send_notice(
                f"[CQ:at,qq={admin}] ⚠️ 挂机号触发表情验证码，请使用挂机号人工点击完成验证"
            ))
        else:
            logger.warning("未配置 admin_qq，无法通知管理员")

    async def wait_reply(self, timeout=None):
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        while True:
            text = await asyncio.wait_for(self.reply_q.get(), timeout)
            if any(key in text for key in CAPTCHA_KEYS):
                await asyncio.wait_for(self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)
                continue
            return text

    async def cmd(self, text: str, timeout=None):
        """发送指令并等待回复，超时自动重发一次。"""
        await self._captcha_cleared.wait()
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        self._drain_queue(self.reply_q)
        for attempt in (1, 2):
            await self.napcat.send_group(text)
            try:
                return await self.wait_reply(timeout)
            except asyncio.TimeoutError:
                logger.warning("指令「%s」等待超时（第 %d 次）", text, attempt)
        raise TimeoutError(f"指令「{text}」两次均未收到回复")

    async def cmd_once(self, text: str, timeout=None, raise_on_timeout=False):
        """只发送一次并等待回复，适用于状态查询和领取类指令。"""
        await self._captcha_cleared.wait()
        timeout = float(timeout or self.cfg.get("reply_timeout", 60))
        self._drain_queue(self.reply_q)
        await self.napcat.send_group(text)
        try:
            return await self.wait_reply(timeout)
        except asyncio.TimeoutError:
            logger.warning("指令「%s」发送一次后未收到回复", text)
            if raise_on_timeout:
                raise
            return ""

    @staticmethod
    def _drain_queue(queue):
        while not queue.empty():
            queue.get_nowait()

    async def _wait_bounty_done(self, timeout: float):
        try:
            await asyncio.wait_for(self.bounty_done_q.get(), timeout)
        except asyncio.TimeoutError:
            logger.warning("悬赏令结束提醒超时，尝试直接结算")

    # ---------- 状态恢复 ----------

    async def recover_state(self, state: str):
        """状态欠佳时出关再回满，随后保持原闭关状态。"""
        if state == "闭关中":
            await self.cmd("出关")
            await self.cmd("闭关")
        elif state == "宗门闭关中":
            await self.cmd("宗门出关")
            await self.cmd("宗门闭关")
        else:
            await self.cmd("闭关")
            await self.cmd("出关")

    # ---------- 宗门任务 ----------

    async def refresh_sect_task(self):
        response = await self.cmd("宗门任务刷新")
        while "时间还没到" in response:
            seconds = parse_cooldown_seconds(response)
            logger.info("宗门任务刷新冷却 %d 秒", seconds)
            await asyncio.sleep(seconds + 2)
            response = await self.cmd("宗门任务刷新")
        return response

    async def do_sect_tasks(self, status: DailyStatus):
        state = status.state
        completed = 0
        for index in range(status.sect_left):
            logger.info("宗门任务第 %d/%d 轮", index + 1, status.sect_left)
            response = await self.cmd("宗门任务接取")
            if "已完成4次" in response:
                return completed
            retries = 0
            while True:
                task_type = parse_task_type(response)
                if task_type not in ("除魔令", "宗门密令"):
                    if task_type:
                        logger.info("刷出「%s」，刷新跳过", task_type)
                    else:
                        logger.warning("无法识别宗门任务，刷新重试")
                    response = await self.refresh_sect_task()
                    continue
                result = await self.cmd("宗门任务完成")
                if "恭喜道友完成宗门任务" in result:
                    logger.info("宗门任务完成")
                    completed += 1
                    break
                if "已完成4次" in result:
                    return completed
                if "状态欠佳" not in result:
                    logger.error("宗门任务完成返回异常：%s", result[:150])
                    return completed
                retries += 1
                if retries >= 4:
                    logger.error("状态恢复连续失败，跳过本轮宗门任务")
                    return completed
                if retries >= 3:
                    wait_seconds = int(self.cfg.get("state_recover_wait_seconds", 300))
                    logger.warning("状态欠佳，等待 %d 秒后重试", wait_seconds)
                    await asyncio.sleep(wait_seconds)
                await self.recover_state(state)
                response = await self.cmd("宗门任务接取")
        return completed

    # ---------- 悬赏令 ----------

    async def _settle_bounty(self):
        result = await self.cmd("悬赏令结算")
        if "任务达成" in result:
            reward = re.search(r"增加修为(\d+)", result)
            logger.info("悬赏令结算完成，增加修为 %s", reward.group(1) if reward else "未知")
        else:
            logger.warning("悬赏令结算返回：%s", result[:150])

    async def do_bounties(self, status: DailyStatus):
        state = status.state
        completed = 0
        for index in range(status.bounty_left):
            logger.info("悬赏令第 %d/%d 轮", index + 1, status.bounty_left)
            if state == "闭关中":
                await self.cmd("出关")
                state = "空闲中"
            elif state == "宗门闭关中":
                await self.cmd("宗门出关")
                state = "空闲中"
            response = await self.cmd("悬赏令刷新")
            if "次数已用尽" in response:
                return completed
            if "宗门闭关室中" in response:
                await self.cmd("宗门出关")
                state = "空闲中"
                response = await self.cmd("悬赏令刷新")
            tasks = parse_bounty_list(response)
            if not tasks:
                logger.error("悬赏令列表解析失败：%s", response[:200])
                return completed
            best = max(tasks, key=lambda task: (task.rate, task.reward))
            self._drain_queue(self.bounty_done_q)
            result = await self.cmd(f"悬赏令接取{best.idx}")
            if "悬赏令接取成功" not in result:
                logger.error("悬赏令接取失败：%s", result[:150])
                return completed
            minutes = parse_minutes(result) or float(self.cfg.get("bounty_default_minutes", 10))
            logger.info("悬赏令已接取，预计 %.1f 分钟", minutes)
            await self._wait_bounty_done(minutes * 60 + 120)
            await self._settle_bounty()
            completed += 1
            state = "空闲中"
        return completed

    async def resume_bounty(self):
        logger.warning("检测到悬赏令进行中，等待结束后结算")
        await self._wait_bounty_done(BOUNTY_RESUME_TIMEOUT)
        await self._settle_bounty()

    # ---------- 每日主流程 ----------

    async def run_daily(self):
        async with self.op_lock:
            await self._run_daily_flow()

    async def _run_daily_flow(self):
        logger.info("========== 四项日常开始 ==========")
        # 状态查询只发送一次；超时交给外层任务重试，避免 cmd() 的自动重发
        # 造成群里出现两条「日常」。
        response = await self.cmd_once("日常", raise_on_timeout=True)
        status = parse_daily(response)
        logger.info("当前状态：%s", daily_summary(status))
        original_state = status.state
        if status.bounty_in_progress:
            await self.resume_bounty()
            return

        # 本轮只发送一次「日常」。如果启动查询已经显示四项全部完成，
        # 直接结束本轮，避免为了重复确认再次发送相同指令。
        if (
            status.signed
            and status.pill_done
            and status.sect_left == 0
            and status.bounty_left == 0
        ):
            logger.info("今日四项日常已经完成，跳过后续查询")
            return

        signed_done = status.signed
        pill_done = status.pill_done
        if not status.signed:
            result = await self.cmd("修仙签到")
            signed_done = "签到成功" in result or "今日已签" in result
            if not signed_done:
                logger.warning("签到返回异常：%s", result[:150])
        if not status.pill_done:
            # 丹药领取只发送一次；Snowluma/部分实现的回复可能没有 @，
            # 但配置 bot_qq 后仍会进入回复队列。
            result = await self.cmd_once("宗门丹药领取")
            pill_done = any(
                word in result for word in ("成功领取到丹药", "今日已领", "已领取")
            )
        sect_completed = 0
        if status.sect_left > 0:
            sect_completed = await self.do_sect_tasks(status)
        bounty_completed = 0
        if status.bounty_left > 0:
            bounty_completed = await self.do_bounties(status)

        # 依靠首次清单和各任务的成功返回判断本轮结果，不再发送第二次「日常」。
        if status.bounty_left > 0 and original_state in ("闭关中", "宗门闭关中"):
            # 任务流程结束后恢复原闭关状态；不额外查询状态，避免增加游戏指令。
            await self.cmd("宗门闭关" if original_state == "宗门闭关中" else "闭关")
        complete = (
            signed_done
            and pill_done
            and sect_completed == status.sect_left
            and bounty_completed == status.bounty_left
        )
        if complete:
            logger.info("========== 今日四项日常全部完成 ==========")
        else:
            logger.warning(
                "四项日常未能全部确认：签到=%s 丹药=%s 宗门任务=%d/%d 悬赏令=%d/%d",
                signed_done,
                pill_done,
                sect_completed,
                status.sect_left,
                bounty_completed,
                status.bounty_left,
            )
