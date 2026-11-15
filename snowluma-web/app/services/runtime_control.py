# -*- coding: utf-8 -*-
"""Runtime 控制服务：Web 层操作机器人的唯一入口。"""

import asyncio

from sqlalchemy.orm import sessionmaker

from ..runtime.runtime import BotRuntime, OperationBusy
from .config_schema import ConfigError
from .config_service import ConfigService


class RuntimeControlService:
    def __init__(self, engine, session_factory: sessionmaker,
                 config_service: ConfigService):
        self.engine = engine
        self.session_factory = session_factory
        self.config = config_service
        self.runtime: BotRuntime | None = None

    def load_bot_config(self) -> dict:
        with self.session_factory() as db:
            return self.config.load_bot_cfg(db)

    def start_bot(self) -> BotRuntime:
        """创建并启动 BotRuntime（配置来自数据库）。

        必填字段（ws_url/group_id/self_qq）缺失或非法时拒绝启动。
        """
        if self.runtime is not None:
            raise OperationBusy("机器人已在运行")
        cfg = self.load_bot_config()
        from .config_schema import FIELD_DEFS
        missing = [
            f["label"] for f in FIELD_DEFS
            if f.get("required") and cfg.get(f["name"]) in (None, "")
        ]
        if missing:
            raise ConfigError(
                "配置不完整，无法启动机器人，缺少：" + "、".join(missing)
                + "（请在连接配置页填写）")
        runtime = BotRuntime(
            cfg,
            on_event=self._record_event,
        )
        self.runtime = runtime
        asyncio.get_running_loop().create_task(runtime.start())
        return runtime

    async def stop_bot(self) -> None:
        if self.runtime is None:
            return
        runtime, self.runtime = self.runtime, None
        await runtime.shutdown()

    def reload_configuration(self, actor: str, source_ip: str | None) -> dict:
        """从数据库重读配置并应用到运行中的机器人。

        返回应用状态；机器人未运行时仅返回 {applied: False}。
        """
        if self.runtime is None:
            return {"applied": False, "reason": "机器人未运行"}
        with self.session_factory() as db:
            values = self.config.load_values(db, include_secrets=True)
            new_cfg = self.config.load_bot_cfg(db)
        old_cfg = self.runtime.cfg
        changed = [k for k, v in values.items() if old_cfg.get(k) != v
                   and not k.startswith("_")]
        secrets_changed = [k for k in changed
                           if k in ("access_token",)]
        result = self.runtime.apply_config(new_cfg, changed, secrets_changed)
        with self.session_factory() as db:
            self.config.auth.audit(
                db, actor, "config.apply", "bot_settings", "success",
                {"changed": changed}, source_ip)
            db.commit()
        result["applied"] = True
        result["changed"] = changed
        return result

    def _record_event(self, kind: str, summary: str):
        from ..db.engine import record_runtime_event
        record_runtime_event(self.engine, kind, summary)
