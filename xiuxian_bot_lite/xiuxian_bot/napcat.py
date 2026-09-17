"""OneBot v11 正向 WebSocket 客户端。"""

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
        self._echo_futures = {}

    async def _connect_ws(self):
        headers = []
        if self.cfg.get("access_token"):
            headers.append(("Authorization", f"Bearer {self.cfg['access_token']}"))
        try:
            return await websockets.connect(
                self.cfg["ws_url"], additional_headers=headers, max_size=2**22
            )
        except TypeError as exc:
            if "additional_headers" not in str(exc):
                raise
            return await websockets.connect(
                self.cfg["ws_url"], extra_headers=headers, max_size=2**22
            )

    async def run(self):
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
            except Exception as exc:
                logger.error("NapCat 连接断开/失败：%r，%d 秒后重连", exc, backoff)
            finally:
                self.online.clear()
                self.ws = None
                if ws is not None:
                    await ws.close()
            if not self._stopped:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _handle(self, raw: str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        echo = data.get("echo")
        if echo and echo in self._echo_futures:
            future = self._echo_futures[echo]
            if not future.done():
                future.set_result(data)
            return
        if data.get("post_type") != "message" or data.get("message_type") != "group":
            return
        if int(data.get("group_id", 0)) != int(self.cfg["group_id"]):
            return
        message = data.get("message")
        at_me = False
        parts = []
        if isinstance(message, list):
            for segment in message:
                segment_type = segment.get("type")
                segment_data = segment.get("data") or {}
                if segment_type == "at" and str(segment_data.get("qq")) == str(self.cfg["self_qq"]):
                    at_me = True
                elif segment_type == "text":
                    parts.append(segment_data.get("text", ""))
        elif isinstance(message, str):
            at_me = f"qq={self.cfg['self_qq']}" in message
            parts.append(re.sub(r"\[CQ:[^\]]+\]", "", message))
        text = "".join(parts).strip()
        if not at_me and self.cfg.get("self_name") and text.startswith(f"@{self.cfg['self_name']}"):
            at_me = True
        if text or at_me:
            await self.on_group_message(text, data.get("user_id", 0), at_me, data)

    async def _wait_for_ws(self, timeout=15):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if self.online.is_set() and self.ws is not None:
                return self.ws
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise ConnectionError("NapCat 当前未连接，等待重连超时")
            await asyncio.wait_for(self.online.wait(), remaining)

    async def send_group(self, text: str):
        async with self._send_lock:
            interval = float(self.cfg.get("send_interval", 2.0))
            elapsed = asyncio.get_running_loop().time() - self._last_send
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)
            ws = await self._wait_for_ws()
            echo = uuid.uuid4().hex
            future = asyncio.get_running_loop().create_future()
            self._echo_futures[echo] = future
            payload = {
                "action": "send_group_msg",
                "params": {"group_id": int(self.cfg["group_id"]), "message": text},
                "echo": echo,
            }
            try:
                await ws.send(json.dumps(payload, ensure_ascii=False))
                response = await asyncio.wait_for(future, 15)
                if response.get("retcode") != 0:
                    raise RuntimeError(f"发送群消息失败：{response}")
                self._last_send = asyncio.get_running_loop().time()
                logger.info("→ %s", text)
            finally:
                self._echo_futures.pop(echo, None)

    async def call_api(self, action: str, params=None, timeout=15):
        ws = await self._wait_for_ws(timeout)
        echo = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._echo_futures[echo] = future
        try:
            await ws.send(json.dumps({"action": action, "params": params or {}, "echo": echo}))
            response = await asyncio.wait_for(future, timeout)
            if response.get("retcode") != 0:
                raise RuntimeError(f"{action} 失败：{response}")
            return response.get("data") or {}
        finally:
            self._echo_futures.pop(echo, None)

    def stop(self):
        self._stopped = True

