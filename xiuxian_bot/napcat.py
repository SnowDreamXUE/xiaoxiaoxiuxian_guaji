# -*- coding: utf-8 -*-
"""NapCat 客户端（OneBot v11 正向 WebSocket）"""

import asyncio
import json
import logging
import re
import uuid

import websockets

logger = logging.getLogger("xiuxian")


class NapCat:
    def __init__(self, cfg: dict, on_group_message):
        self.cfg = cfg
        self.on_group_message = on_group_message
        self.ws = None
        self.online = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._last_send = 0.0
        self._stopped = False
        self._echo_futures: dict = {}

    async def _connect_ws(self):
        """建立连接；兼容 websockets>=14（additional_headers）与旧版（extra_headers）
        旧版不认识的关键字参数会在 await 时由 create_connection 抛 TypeError"""
        headers = []
        if self.cfg.get("access_token"):
            headers.append(("Authorization", f"Bearer {self.cfg['access_token']}"))
        try:
            return await websockets.connect(
                self.cfg["ws_url"], additional_headers=headers, max_size=2**22
            )
        except TypeError as e:
            if "additional_headers" not in str(e):
                raise
            logger.debug("websockets 旧版 API，改用 extra_headers")
            return await websockets.connect(
                self.cfg["ws_url"], extra_headers=headers, max_size=2**22
            )

    async def run(self):
        """连接 + 断线重连循环"""
        backoff = 5
        while not self._stopped:
            ws = None
            try:
                ws = await self._connect_ws()
                self.ws = ws
                self.online.set()
                backoff = 5
                logger.info("已连接 NapCat：%s", self.cfg["ws_url"])
                async for raw in ws:
                    await self._handle(raw)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("NapCat 连接断开/失败：%r（%s），%d 秒后重连",
                             e, type(e).__name__, backoff)
            finally:
                self.online.clear()
                self.ws = None
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:
                        pass
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def _handle(self, raw: str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        # API 响应（echo 回执）
        echo = data.get("echo")
        if echo and echo in self._echo_futures:
            fut = self._echo_futures[echo]
            if not fut.done():
                fut.set_result(data)
            return
        if data.get("post_type") != "message":
            return
        if data.get("message_type") != "group":
            return
        if int(data.get("group_id", 0)) != int(self.cfg["group_id"]):
            logger.debug("忽略其他群消息：group_id=%s", data.get("group_id"))
            return
        user_id = data.get("user_id", 0)
        msg = data.get("message")
        at_me = False
        parts = []
        if isinstance(msg, list):
            for seg in msg:
                seg_type = seg.get("type")
                seg_data = seg.get("data") or {}
                if seg_type == "at":
                    if str(seg_data.get("qq", "")) == str(self.cfg["self_qq"]):
                        at_me = True
                elif seg_type == "reply":
                    continue
                elif seg_type == "text":
                    parts.append(seg_data.get("text", ""))
        elif isinstance(msg, str):
            # 字符串格式（CQ 码）
            if f"qq={self.cfg['self_qq']}" in msg:
                at_me = True
            parts.append(re.sub(r"\[CQ:[^\]]+\]", "", msg))
        text = "".join(parts).strip()
        # 兜底：某些 NapCat 消息格式会把 @ 转为纯文本（如「@雪凌樱」）
        if not at_me and self.cfg.get("self_name"):
            if text.startswith(f"@{self.cfg['self_name']}"):
                at_me = True
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug("群消息 [user=%s] at_me=%s msg=%s text=%s",
                         user_id, at_me,
                         json.dumps(msg, ensure_ascii=False)[:150], text[:50])
        if text or at_me:
            await self.on_group_message(text, user_id, at_me, data)

    async def _wait_for_ws(self, timeout: float = 15):
        """等待可用 WebSocket，避免断线重连窗口访问 None。"""
        loop = asyncio.get_event_loop()
        deadline = loop.time() + float(timeout)
        while True:
            if self.online.is_set() and self.ws is not None:
                return self.ws
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise ConnectionError("NapCat 当前未连接，等待重连超时")
            if self.online.is_set():
                # online 与 ws 更新之间只会有极短窗口，避免 Event 已 set 时忙等。
                await asyncio.sleep(min(0.05, remaining))
            else:
                try:
                    await asyncio.wait_for(self.online.wait(), remaining)
                except asyncio.TimeoutError as e:
                    raise ConnectionError(
                        "NapCat 当前未连接，等待重连超时") from e

    async def _send_message(self, action: str, params: dict, text: str):
        """限速发送消息，并校验 NapCat 回执。"""
        async with self._send_lock:
            interval = float(self.cfg.get("send_interval", 2.0))
            elapsed = asyncio.get_event_loop().time() - self._last_send
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)
            ws = await self._wait_for_ws()
            self._last_send = asyncio.get_event_loop().time()
            echo = uuid.uuid4().hex
            fut = asyncio.get_event_loop().create_future()
            self._echo_futures[echo] = fut
            payload = {"action": action, "params": params, "echo": echo}
            try:
                await ws.send(json.dumps(payload, ensure_ascii=False))
                resp = await asyncio.wait_for(fut, timeout=15)
                if resp.get("retcode") != 0:
                    raise RuntimeError(
                        "%s 失败 retcode=%s：%s"
                        % (action,
                           resp.get("retcode"),
                           resp.get("wording") or resp.get("message"))
                    )
                logger.info("→ %s", text)
            finally:
                self._echo_futures.pop(echo, None)

    async def send_group(self, text: str):
        """限速发送群消息（防止发送过快触发游戏验证）。"""
        await self._send_message(
            "send_group_msg",
            {"group_id": int(self.cfg["group_id"]), "message": text},
            text,
        )

    async def send_private(self, text: str, user_id):
        """限速发送私聊消息给指定 QQ。"""
        await self._send_message(
            "send_private_msg",
            {"user_id": int(user_id), "message": text},
            text,
        )

    async def call_api(self, action: str, params: dict = None, timeout: float = 15) -> dict:
        """调用 OneBot API 并返回 data 字段"""
        ws = await self._wait_for_ws(timeout)
        echo = uuid.uuid4().hex
        fut = asyncio.get_event_loop().create_future()
        self._echo_futures[echo] = fut
        payload = {"action": action, "params": params or {}, "echo": echo}
        try:
            await ws.send(json.dumps(payload))
            resp = await asyncio.wait_for(fut, timeout=timeout)
            if resp.get("retcode") != 0:
                raise RuntimeError(
                    "%s 失败 retcode=%s：%s"
                    % (action, resp.get("retcode"), resp.get("wording") or resp.get("message"))
                )
            return resp.get("data") or {}
        finally:
            self._echo_futures.pop(echo, None)

    def stop(self):
        self._stopped = True
