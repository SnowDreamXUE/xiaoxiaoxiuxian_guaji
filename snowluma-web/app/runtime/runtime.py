# -*- coding: utf-8 -*-
"""BotRuntime：单实例机器人生命周期、调度器、状态快照与受控操作。

Web 层只能通过本类的显式方法操作机器人，不能直接触碰内部字段。
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from datetime import timedelta

from ..bot import SnowLumaBot
from ..log_setup import setup_logging
from ..tz import naive_now

logger = logging.getLogger("snowluma")

# 定时任务异常重试策略（与旧版一致：最多 3 次，间隔 5 分钟）
RETRY_ATTEMPTS = 3
RETRY_INTERVAL = 300

# 热加载安全的字段（列表/开关/数值）；连接类字段变更需要受控重连
HOT_RELOAD_FIELDS = (
    "default_state", "realm_type", "master_qq", "daily_hour",
    "dual_cultivation", "dual_time", "send_interval", "api_timeout",
    "reply_timeout", "captcha_ai_enabled", "captcha_click_action",
    "reconnect_initial_seconds", "reconnect_max_seconds",
    "market_monitor", "admin_qq", "bot_qq", "captcha_notify_mode",
    "auto_gift_enabled",
)
CONNECTION_FIELDS = ("ws_url", "access_token", "group_id", "self_qq")


class OperationBusy(RuntimeError):
    """同名受控任务已在执行。"""


class _RecentErrorsHandler(logging.Handler):
    def __init__(self, capacity: int = 30):
        super().__init__(level=logging.ERROR)
        self.records: deque = deque(maxlen=capacity)

    def emit(self, record):
        try:
            self.records.append({
                "time": time.strftime("%m-%d %H:%M:%S",
                                      time.localtime(record.created)),
                "message": record.getMessage()[:300],
            })
        except Exception:
            pass


class BotRuntime:
    def __init__(self, cfg: dict, on_event=None):
        if not logging.getLogger("snowluma").handlers:
            setup_logging(
                cfg.get("log_file", "log/snowluma.log"),
                debug=bool(cfg.get("debug", False)),
                backup_days=int(cfg.get("log_backup_days", 30)),
            )
        self.cfg = cfg
        self.bot = SnowLumaBot(cfg)
        self.on_event = on_event or (lambda kind, summary: None)
        self._ws_task: asyncio.Task | None = None
        self._scheduler_task: asyncio.Task | None = None
        self._ops: dict[str, asyncio.Task] = {}
        self._stopped = False
        self._last_schedule_log = 0.0
        self.errors = _RecentErrorsHandler()
        logging.getLogger("snowluma").addHandler(self.errors)
        # 运行值（与持久默认值分开建模）
        self.runtime_switches = {
            "market_monitor": False,   # 启动时由 start() 按默认值开启
            "dual_cultivation": bool(cfg.get("dual_cultivation")),
            "beichuangong": bool(cfg.get("master_qq")),
        }

    # ---------- 生命周期 ----------

    async def start(self):
        """启动连接与调度；登录号校正、立即执行一次每日流程（与旧版一致）。"""
        self._stopped = False
        self._ws_task = asyncio.create_task(self.bot.client.run())
        logger.info(
            "SnowLuma Web 启动（群 %s，挂机号 %s），目标地址：%s",
            self.cfg["group_id"], self.cfg["self_qq"], self.cfg["ws_url"],
        )
        self.on_event("lifecycle", "机器人连接启动")
        asyncio.create_task(self._post_connect_flow())
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def _post_connect_flow(self):
        """连接在线后：登录号校正 → 稳定等待 → 通用指令循环 → 立即每日流程 → 坊市默认。"""
        try:
            await self.bot.client.online.wait()
            try:
                login = await self.bot.client.call_api("get_login_info")
                logger.info("SnowLuma 登录号：%s(%s)",
                            login.get("nickname"), login.get("user_id"))
                if str(login.get("user_id")) != str(self.cfg["self_qq"]):
                    logger.warning(
                        "配置 self_qq=%s 与实际登录号不一致，已自动校正为 %s",
                        self.cfg["self_qq"], login.get("user_id"))
                    self.cfg["self_qq"] = login["user_id"]
                self.cfg["self_name"] = login.get("nickname") or ""
            except Exception as error:
                logger.error("获取 SnowLuma 登录号失败：%s（将继续使用配置值）",
                             error)
            self.on_event("connect", "已连接并获取登录信息")
            logger.info("等待 5 秒让连接稳定后开始挂机流程")
            await asyncio.sleep(5)
            self.bot._spawn(self.bot.custom_commands_loop())
            await self.run_with_retries(self.bot.run_daily, "每日流程")
            if self.cfg.get("market_monitor", True):
                await self.bot.set_market_monitor(True)
                self.runtime_switches["market_monitor"] = True
            else:
                logger.info("坊市监控未开启（配置 market_monitor=false）")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("启动流程异常")

    async def shutdown(self):
        """停止接收新工作、取消并等待后台任务、关闭连接。"""
        self._stopped = True
        self.bot.client.stop()
        for task in self._ops.values():
            task.cancel()
        for task in list(self.bot._bg_tasks):
            task.cancel()
        if self._scheduler_task:
            self._scheduler_task.cancel()
        if self.bot._bg_tasks:
            await asyncio.gather(*self.bot._bg_tasks, return_exceptions=True)
        for name, task in list(self._ops.items()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._ops.clear()
        if self._ws_task and not self._ws_task.done():
            self._ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ws_task
        self.on_event("lifecycle", "机器人已停止")

    @staticmethod
    async def run_with_retries(fn, description: str,
                               attempts: int = RETRY_ATTEMPTS):
        """执行可恢复的定时流程，失败后按固定间隔重试（旧版策略）。"""
        for attempt in range(1, attempts + 1):
            try:
                await fn()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("%s异常（第 %d 次尝试）", description, attempt)
                if attempt < attempts:
                    await asyncio.sleep(RETRY_INTERVAL)

    # ---------- 调度器（Asia/Shanghai） ----------

    async def _scheduler_loop(self):
        schedule_items = [
            (int(self.cfg.get("daily_hour", 8)), 0,
             self.bot.run_daily, "每日流程"),
            (12, 31, self.bot.explore_secret_realm, "秘境探索"),
            (22, 0, self.bot.nightly_check, "晚间查漏"),
            (int(self.cfg["dual_time"][:2]), int(self.cfg["dual_time"][3:5]),
             self.bot.run_dual_cultivation, "双修"),
        ]
        if not self.cfg.get("dual_cultivation", False):
            logger.info("双修默认关闭（dual_cultivation=false），"
                        "可通过管理员指令或网页开启")
        while not self._stopped:
            try:
                now = naive_now()
                upcoming = []
                for hour, minute, fn, description in schedule_items:
                    target = now.replace(hour=hour, minute=minute,
                                         second=0, microsecond=0)
                    if target <= now:
                        target += timedelta(days=1)
                    upcoming.append((target, fn, description))
                next_target, next_fn, next_description = min(
                    upcoming, key=lambda item: item[0])
                wait_seconds = (next_target - naive_now()).total_seconds()
                if time.monotonic() - self._last_schedule_log > 3500:
                    logger.info(
                        "下一次执行：%s @ %s（%.1f 小时后）",
                        next_description,
                        next_target.strftime("%m-%d %H:%M"),
                        wait_seconds / 3600,
                    )
                    self._last_schedule_log = time.monotonic()
                await asyncio.sleep(max(wait_seconds, 0.5))
                if self._stopped:
                    return
                await self.run_with_retries(next_fn, next_description)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("调度循环异常，10 秒后恢复调度")
                await asyncio.sleep(10)

    # ---------- 配置热更新 ----------

    def apply_config(self, new_cfg: dict, changed: list[str],
                     secrets_changed: list[str]) -> dict:
        """应用新配置：安全字段热加载；连接字段变更时受控重连。"""
        connection_changed = [f for f in changed + secrets_changed
                              if f in CONNECTION_FIELDS]
        self.cfg.update({k: v for k, v in new_cfg.items()})
        self.bot.update_injected_config(new_cfg)
        self.bot._captcha_ai = type(self.bot._captcha_ai)(self.cfg)
        # debug 开关热生效：直接调整日志级别，无需重启
        if "debug" in changed:
            logging.getLogger("snowluma").setLevel(
                logging.DEBUG if self.cfg.get("debug") else logging.INFO)
        result = {"hot_applied": [f for f in changed
                                  if f in HOT_RELOAD_FIELDS],
                  "connection_restart": connection_changed,
                  "secrets_changed": secrets_changed}
        if connection_changed and not self._stopped:
            logger.warning("连接配置变更（%s），执行受控重连",
                           "、".join(connection_changed))
            self.on_event("config", "连接配置变更，受控重连")
            asyncio.get_running_loop().create_task(self._restart_ws())
        else:
            self.on_event(
                "config", "配置已应用：%s" % ("、".join(changed) or "无字段变更"))
        return result

    async def _restart_ws(self):
        """受控重连：取消旧连接任务并重新启动。"""
        old = self._ws_task
        self.bot.client.stop()
        if old and not old.done():
            old.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await old
        self.bot.client._stopped = False
        self.bot.client.online.clear()
        self.bot.client.ws = None
        self._ws_task = asyncio.create_task(self.bot.client.run())
        self.on_event("connect", "WebSocket 受控重连已启动")

    # ---------- 受控操作 ----------

    def _run_op(self, name: str, coro_factory):
        """启动命名受控任务；同名任务执行中时拒绝（防重复并发）。"""
        task = self._ops.get(name)
        if task is not None and not task.done():
            raise OperationBusy(f"「{name}」正在执行中，请等待完成")
        self._ops[name] = asyncio.create_task(coro_factory())
        self.on_event("operation", f"手动操作：{name}")
        return self._ops[name]

    def op_state(self, name: str) -> str:
        task = self._ops.get(name)
        if task is None:
            return "idle"
        return "running" if not task.done() else (
            "success" if task.exception() is None else "failed")

    def op_result(self, name: str):
        task = self._ops.get(name)
        if task is None or not task.done():
            return None
        return task.exception()

    def start_daily(self):
        return self._run_op("每日流程", lambda: self.run_with_retries(
            self.bot.run_daily, "手动每日流程"))

    def nightly_check(self):
        return self._run_op("晚间查漏", lambda: self.run_with_retries(
            self.bot.nightly_check, "手动晚间查漏"))

    def explore_secret_realm(self):
        return self._run_op("秘境探索", lambda: self.run_with_retries(
            self.bot.explore_secret_realm, "手动秘境探索"))

    def start_herb_listing(self):
        if self.bot._herb_listing_active:
            raise OperationBusy("药材上架正在执行中")
        return self._run_op("药材上架", self.bot.run_herb_listing)

    def set_market_monitor(self, enabled: bool):
        async def _run():
            await self.bot.set_market_monitor(enabled)
            self.runtime_switches["market_monitor"] = enabled
        return _run()

    async def set_dual_cultivation(self, enabled: bool) -> str:
        result = self.bot.set_dual_cultivation_enabled(enabled)
        self.runtime_switches["dual_cultivation"] = enabled
        self.on_event("operation", f"双修开关：{result}")
        return result

    async def set_beichuangong(self, enabled: bool) -> str:
        result = self.bot.set_beichuangong_enabled(enabled)
        self.runtime_switches["beichuangong"] = enabled
        self.on_event("operation", f"传功提醒开关：{result}")
        return result

    # ---------- 状态快照 ----------

    def get_status(self) -> dict:
        client = self.bot.client
        return {
            "online": client.online.is_set() and not self._stopped,
            "stopped": self._stopped,
            "ws_url": self.cfg.get("ws_url", ""),
            "group_id": self.cfg.get("group_id"),
            "self_qq": self.cfg.get("self_qq"),
            "self_name": self.cfg.get("self_name") or "",
            "captcha_pending": not self.bot._captcha_cleared.is_set(),
            "secret_realm_active": self.bot._secret_realm_active,
            "herb_listing_active": self.bot._herb_listing_active,
            "runtime_switches": dict(self.runtime_switches),
            "operations": {name: self.op_state(name) for name in self._ops},
            "recent_errors": list(self.errors.records)[-10:],
            "bg_task_count": len(self.bot._bg_tasks),
        }
