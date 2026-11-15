# -*- coding: utf-8 -*-
"""SnowLuma WebSocket 客户端。"""

import asyncio
import inspect
import json
import logging
import uuid

import websockets

logger = logging.getLogger("snowluma")


class SnowLuma:
    def __init__(self, cfg: dict, on_message):
        self.cfg = cfg
        self.on_message = on_message
        self.ws = None
        self.online = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._last_send = 0.0
        self._stopped = False
        self._echo_futures: dict = {}

    async def _connect_ws(self):
        headers = []
        token = str(self.cfg.get("access_token") or "").strip()
        if token:
            headers.append(("Authorization", f"Bearer {token}"))
        kwargs = {"max_size": 2**22}
        if headers:
            kwargs["additional_headers"] = headers
        try:
            return await websockets.connect(self.cfg["ws_url"], **kwargs)
        except TypeError as error:
            if "additional_headers" not in str(error):
                raise
            kwargs.pop("additional_headers", None)
            if headers:
                kwargs["extra_headers"] = headers
            return await websockets.connect(self.cfg["ws_url"], **kwargs)

    async def run(self):
        backoff = max(float(self.cfg.get("reconnect_initial_seconds", 5)), 1)
        max_backoff = max(float(self.cfg.get("reconnect_max_seconds", 60)), backoff)
        while not self._stopped:
            ws = None
            try:
                ws = await self._connect_ws()
                self.ws = ws
                self.online.set()
                backoff = max(float(self.cfg.get("reconnect_initial_seconds", 5)), 1)
                logger.info("已连接 SnowLuma：%s", self.cfg["ws_url"])
                async for raw in ws:
                    await self._handle(raw)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error("SnowLuma 连接断开/失败：%r（%s），%g 秒后重连", error, type(error).__name__, backoff)
            finally:
                self.online.clear()
                self.ws = None
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:
                        pass
            if not self._stopped:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, max_backoff)

    async def _handle(self, raw):
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            logger.warning("收到非 JSON 消息，已忽略：%s", str(raw)[:500])
            return
        if not isinstance(data, dict):
            logger.debug("收到非对象 JSON，已忽略：%s", data)
            return

        echo = data.get("echo")
        if echo and echo in self._echo_futures:
            future = self._echo_futures[echo]
            if not future.done():
                future.set_result(data)
            return

        if (
            data.get("post_type") == "meta_event"
            and data.get("meta_event_type") == "heartbeat"
        ):
            return

        logger.debug("← SnowLuma 原始消息：%s", json.dumps(data, ensure_ascii=False))
        # region debug-point daily-message-shape
        if data.get("post_type") == "message":
            logger.debug(
                "SnowLuma 消息结构：message_type=%s group_id=%s segments=%s",
                data.get("message_type"), data.get("group_id"),
                [segment.get("type") for segment in data.get("message", [])
                 if isinstance(segment, dict)],
            )
        # endregion
        result = self.on_message(data)
        if inspect.isawaitable(result):
            await result

    async def _wait_for_ws(self, timeout: float = 15):
        """等待可用 WebSocket，避免断线重连窗口访问 None。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + float(timeout)
        while True:
            if self.online.is_set() and self.ws is not None:
                return self.ws
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise ConnectionError("SnowLuma 当前未连接，等待重连超时")
            if self.online.is_set():
                await asyncio.sleep(min(0.05, remaining))
            else:
                try:
                    await asyncio.wait_for(self.online.wait(), remaining)
                except asyncio.TimeoutError as error:
                    raise ConnectionError(
                        "SnowLuma 当前未连接，等待重连超时"
                    ) from error

    async def _send_message(self, action: str, params: dict, text: str):
        """限速发送 OneBot API 请求，并校验回执。"""
        async with self._send_lock:
            interval = float(self.cfg.get("send_interval", 2.0))
            elapsed = asyncio.get_running_loop().time() - self._last_send
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)

            ws = await self._wait_for_ws()
            self._last_send = asyncio.get_running_loop().time()
            echo = uuid.uuid4().hex
            future = asyncio.get_running_loop().create_future()
            self._echo_futures[echo] = future
            payload = {"action": action, "params": params, "echo": echo}
            try:
                await ws.send(json.dumps(payload, ensure_ascii=False))
                response = await asyncio.wait_for(
                    future, float(self.cfg.get("api_timeout", 15))
                )
                if response.get("retcode") != 0:
                    raise RuntimeError(
                        "%s 失败 retcode=%s：%s"
                        % (
                            action,
                            response.get("retcode"),
                            response.get("wording") or response.get("message"),
                        )
                    )
                logger.info("→ %s", text)
            finally:
                self._echo_futures.pop(echo, None)

    async def send_group(self, text: str):
        await self._send_message(
            "send_group_msg",
            {"group_id": int(self.cfg["group_id"]), "message": text},
            text,
        )

    async def send_private(self, text: str, user_id):
        await self._send_message(
            "send_private_msg",
            {"user_id": int(user_id), "message": text},
            text,
        )

    async def call_api(
        self, action: str, params: dict = None, timeout: float = 15
    ) -> dict:
        """调用 OneBot API 并返回 data 字段。"""
        ws = await self._wait_for_ws(timeout)
        echo = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._echo_futures[echo] = future
        payload = {"action": action, "params": params or {}, "echo": echo}
        try:
            await ws.send(json.dumps(payload, ensure_ascii=False))
            response = await asyncio.wait_for(future, timeout)
            if response.get("retcode") != 0:
                raise RuntimeError(
                    "%s 失败 retcode=%s：%s"
                    % (
                        action,
                        response.get("retcode"),
                        response.get("wording") or response.get("message"),
                    )
                )
            return response.get("data") or {}
        finally:
            self._echo_futures.pop(echo, None)

    def stop(self):
        self._stopped = True
