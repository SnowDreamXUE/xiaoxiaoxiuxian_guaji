# -*- coding: utf-8 -*-
"""配置服务：读写 bot_settings（含版本乐观锁）、列表配置 CRUD、secret 脱敏。"""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.service import AuthService
from ..models.orm import (
    BotSetting, BotSettingValue, CaptchaAiProvider, CaptchaAiSetting,
    CustomCommand, DualPartner, GiftWhitelist,
)
from ..secrets import SecretBox
from ..tz import naive_now
from .config_schema import (
    FIELD_DEFS, SECRET_FIELDS, ConfigError, validate_field,
    validate_full_config,
)

SINGLETON_ID = 1


class VersionConflict(Exception):
    def __init__(self, current_version: int):
        super().__init__("配置已被他人修改，请刷新后重试")
        self.current_version = current_version


class ConfigService:
    def __init__(self, secret_box: SecretBox, auth: AuthService):
        self.secret_box = secret_box
        self.auth = auth

    # ---------- 主配置 ----------

    def ensure_singleton(self, db: Session) -> BotSetting:
        setting = db.get(BotSetting, SINGLETON_ID)
        if setting is None:
            setting = BotSetting(id=SINGLETON_ID, version=1)
            db.add(setting)
            db.flush()
        return setting

    def get_version(self, db: Session) -> int:
        setting = self.ensure_singleton(db)
        return setting.version

    def load_values(self, db: Session, include_secrets: bool) -> dict:
        """返回 {字段名: 值}。include_secrets=False 时 secret 字段返回 None。"""
        stored = {
            v.field_name: (None if not include_secrets and v.is_secret
                           else (self.secret_box.decrypt(
                               v.field_value.encode("latin1"))
                               if v.is_secret else v.field_value))
            for v in db.scalars(select(BotSettingValue).where(
                BotSettingValue.setting_id == SINGLETON_ID))
        }
        result = {}
        for field in FIELD_DEFS:
            name = field["name"]
            if name in stored and stored[name] is not None:
                raw = stored[name]
            else:
                raw = field["default"]
            try:
                result[name] = validate_field(name, raw)
            except ConfigError:
                result[name] = raw
        return result

    def load_bot_cfg(self, db: Session) -> dict:
        """构建机器人运行所需的 cfg 字典（含解密后的 secret）。"""
        values = self.load_values(db, include_secrets=True)
        return build_runtime_cfg(db, values, self.secret_box)

    def save_main_config(self, db: Session, form_values: dict,
                         expected_version: int, actor: str,
                         source_ip: str | None) -> dict:
        """读取 → 校验 → 事务提交（版本 +1，secret 加密）→ 由调用方应用到 runtime。"""
        setting = self.ensure_singleton(db)
        if setting.version != expected_version:
            raise VersionConflict(setting.version)

        # 合并：先取当前已存值（保证部分页面保存不影响其他字段），
        # 再覆盖本次提交的字段；secret 字段空值表示「未修改」
        current_full = self.load_values(db, include_secrets=True)
        merged = dict(current_full)
        for field in FIELD_DEFS:
            name = field["name"]
            if field["type"] == "secret":
                if name not in form_values:
                    continue  # 未提交该 secret：保留原值
                incoming = str(form_values.get(name) or "").strip()
                if incoming == "":
                    merged[name] = current_full.get(name) or ""  # 保留
                elif incoming == "__CLEAR__":
                    merged[name] = ""
                else:
                    merged[name] = incoming
            elif name in form_values:
                merged[name] = form_values[name]

        validated = validate_full_config({
            k: v for k, v in merged.items()
            if v is not None or k in form_values
        })

        changed_public = []
        changed_secret = []
        current = self.load_values(db, include_secrets=False)
        for name, value in validated.items():
            field = next(f for f in FIELD_DEFS if f["name"] == name)
            if field["type"] == "secret":
                old_val = current[name] or ""
                if value != old_val:
                    changed_secret.append(name)
                    self._upsert_value(db, name, value, is_secret=True)
            else:
                if value != current.get(name):
                    changed_public.append(name)
                self._upsert_value(db, name, value, is_secret=False)

        setting.version += 1
        setting.updated_by = actor
        setting.updated_at = naive_now()
        self.auth.audit(
            db, actor, "config.save", "bot_settings", "success",
            {"changed": changed_public,
             "secrets_changed": changed_secret},
            source_ip)
        db.flush()
        return {
            "version": setting.version,
            "changed": changed_public,
            "secrets_changed": changed_secret,
        }

    def _stored_secret(self, db: Session, name: str) -> str:
        v = db.get(BotSettingValue, (SINGLETON_ID, name))
        if v is None or v.field_value is None:
            return ""
        return self.secret_box.decrypt(v.field_value.encode("latin1"))

    def get_secret_status(self, db: Session, name: str) -> dict:
        """secret 只返回是否已配置与脱敏尾部，绝不返回明文。"""
        stored = db.get(BotSettingValue, (SINGLETON_ID, name))
        configured = stored is not None and stored.field_value
        masked = mask_secret(self._stored_secret(db, name)) \
            if configured else ""
        return {"configured": bool(configured), "masked": masked}

    def _upsert_value(self, db: Session, name: str, value, is_secret: bool):
        v = db.get(BotSettingValue, (SINGLETON_ID, name))
        if value is None:
            text = None
        elif is_secret:
            text = self.secret_box.encrypt(str(value)).decode("latin1")
        else:
            text = json.dumps(value, ensure_ascii=False) \
                if isinstance(value, (list, dict)) else str(value)
        if v is None:
            v = BotSettingValue(setting_id=SINGLETON_ID, field_name=name,
                                field_value=text, is_secret=is_secret)
            db.add(v)
        else:
            v.field_value = text
            v.is_secret = is_secret

    # ---------- 双修名单 ----------

    def list_dual_partners(self, db: Session) -> list[dict]:
        rows = db.scalars(select(DualPartner).order_by(DualPartner.sort_order))
        return [{"id": r.id, "dao_id": r.dao_id, "count": r.count}
                for r in rows]

    def save_dual_partners(self, db: Session, items: list[dict],
                           actor: str) -> None:
        """整表替换：items = [{dao_id, count}]，保持输入顺序。"""
        clean = []
        for idx, item in enumerate(items, 1):
            dao_id = str(item.get("dao_id") or "").strip()
            try:
                count = int(item.get("count"))
            except (TypeError, ValueError):
                raise ConfigError(f"双修名单第 {idx} 项次数必须是正整数")
            if not dao_id or len(dao_id) > 64:
                raise ConfigError(f"双修名单第 {idx} 项道号不能为空")
            if count <= 0:
                raise ConfigError(f"双修名单第 {idx} 项次数必须大于 0")
            clean.append((dao_id, count))
        db.query(DualPartner).delete()
        for order, (dao_id, count) in enumerate(clean):
            db.add(DualPartner(sort_order=order, dao_id=dao_id, count=count))
        self.auth.audit(db, actor, "config.save", "dual_partners",
                        "success", {"count": len(clean)})

    # ---------- 自定义指令 ----------

    def list_custom_commands(self, db: Session,
                             only_enabled: bool = False) -> list[dict]:
        q = select(CustomCommand).order_by(CustomCommand.sort_order)
        rows = db.scalars(q)
        result = []
        for r in rows:
            if only_enabled and not r.enabled:
                continue
            result.append({
                "id": r.id, "time": r.time, "command": r.command,
                "count": r.count, "interval": r.interval,
                "enabled": bool(r.enabled),
            })
        return result

    def save_custom_commands(self, db: Session, items: list[dict],
                             actor: str) -> None:
        clean = []
        for idx, item in enumerate(items, 1):
            time_str = str(item.get("time") or "").strip()
            command = str(item.get("command") or "").strip()
            if not command:
                raise ConfigError(f"自定义指令第 {idx} 项指令不能为空")
            if not validate_time(time_str):
                raise ConfigError(
                    f"自定义指令第 {idx} 项时间必须是 HH:MM 格式")
            try:
                count = int(item.get("count", 1))
                interval = int(float(item.get("interval", 0)))
                enabled = parse_bool(item.get("enabled", True))
            except (TypeError, ValueError):
                raise ConfigError(f"自定义指令第 {idx} 项次数/间隔非法")
            if count < 1 or interval < 0 or len(command) > 255:
                raise ConfigError(f"自定义指令第 {idx} 项次数/间隔/指令非法")
            clean.append((time_str, command, count, interval, enabled))
        db.query(CustomCommand).delete()
        for order, (t, c, n, i, e) in enumerate(clean):
            db.add(CustomCommand(sort_order=order, time=t, command=c,
                                 count=n, interval=i, enabled=e))
        self.auth.audit(db, actor, "config.save", "custom_commands",
                        "success", {"count": len(clean)})

    # ---------- 自动赠送灵石名单 ----------

    def list_gift_whitelist(self, db: Session) -> list[str]:
        rows = db.scalars(select(GiftWhitelist).order_by(GiftWhitelist.sort_order))
        return [r.qq for r in rows]

    def save_gift_whitelist(self, db: Session, qqs: list[str],
                            actor: str) -> None:
        """整表替换：qqs 为 QQ 号字符串列表，保持输入顺序。"""
        clean = []
        for idx, qq in enumerate(qqs, 1):
            text = str(qq or "").strip()
            if not text:
                continue
            if not text.isdigit() or len(text) > 16:
                raise ConfigError(f"自动赠送名单第 {idx} 项必须是 QQ 号数字")
            clean.append(text)
        db.query(GiftWhitelist).delete()
        for order, qq in enumerate(clean):
            db.add(GiftWhitelist(sort_order=order, qq=qq))
        self.auth.audit(db, actor, "config.save", "gift_whitelist",
                        "success", {"count": len(clean)})

    # ---------- 验证码 AI ----------

    def get_captcha_settings(self, db: Session) -> CaptchaAiSetting:
        setting = db.get(CaptchaAiSetting, SINGLETON_ID)
        if setting is None:
            setting = CaptchaAiSetting(id=SINGLETON_ID)
            db.add(setting)
            db.flush()
        return setting

    def save_captcha_settings(self, db: Session, form: dict,
                              actor: str) -> None:
        setting = self.get_captcha_settings(db)
        try:
            setting.enabled = parse_bool(form.get("enabled", True))
            setting.timeout = max(5, min(600, int(form.get("timeout", 60))))
            threshold = float(form.get("confidence_threshold", 0.80))
        except (TypeError, ValueError):
            raise ConfigError("验证码全局设置数值非法")
        if not 0 < threshold <= 1:
            raise ConfigError("置信度阈值必须在 (0, 1] 区间")
        setting.confidence_threshold = threshold
        click = str(form.get("click_action") or "").strip() \
            or "click_inline_keyboard_button"
        setting.click_action = click[:64]
        self.auth.audit(db, actor, "config.save", "captcha_ai_settings",
                        "success", {})

    def list_captcha_providers(self, db: Session,
                               include_secrets: bool = False) -> list[dict]:
        rows = db.scalars(select(CaptchaAiProvider)
                          .order_by(CaptchaAiProvider.sort_order))
        result = []
        for r in rows:
            item = {
                "id": r.id, "name": r.name, "base_url": r.base_url,
                "model": r.model, "enabled": bool(r.enabled),
                "api_key_configured": True,
                "api_key_masked": mask_secret(self.secret_box.decrypt(
                    r.api_key_enc)),
            }
            if include_secrets:
                item["api_key"] = self.secret_box.decrypt(r.api_key_enc)
            result.append(item)
        return result

    def save_captcha_providers(self, db: Session, items: list[dict],
                               actor: str) -> None:
        """整表替换。api_key 为空表示保留原 key（按 name 匹配旧记录）。"""
        old_by_name = {
            r.name: r for r in db.scalars(select(CaptchaAiProvider))}
        clean = []
        for idx, item in enumerate(items, 1):
            name = str(item.get("name") or "").strip()[:64]
            base_url = str(item.get("base_url") or "").strip()[:255]
            model = str(item.get("model") or "").strip()[:128]
            api_key = str(item.get("api_key") or "").strip()
            enabled = parse_bool(item.get("enabled", True))
            if not name:
                raise ConfigError(f"验证码 AI 第 {idx} 项名称不能为空")
            if not base_url.startswith(("http://", "https://")):
                raise ConfigError(
                    f"验证码 AI「{name}」的 base_url 必须是 http(s) 地址")
            if not model:
                raise ConfigError(f"验证码 AI「{name}」的模型不能为空")
            if not api_key:
                old = old_by_name.get(name)
                if old is not None:
                    api_key = self.secret_box.decrypt(old.api_key_enc)
                else:
                    raise ConfigError(
                        f"验证码 AI「{name}」缺少 api_key（新项必填）")
            clean.append((name, api_key, base_url, model, enabled))
        db.query(CaptchaAiProvider).delete()
        for order, (name, key, url, model, enabled) in enumerate(clean):
            db.add(CaptchaAiProvider(
                sort_order=order, name=name,
                api_key_enc=self.secret_box.encrypt(key),
                base_url=url, model=model, enabled=enabled))
        self.auth.audit(db, actor, "config.save", "captcha_ai_providers",
                        "success",
                        {"count": len(clean),
                         "secrets_changed": ["captcha_provider_keys"]})


def validate_time(text: str) -> bool:
    import re
    return bool(re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", text or ""))


def parse_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "on", "是"):
        return True
    if text in ("0", "false", "off", "否", ""):
        return False
    return default


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return value[:4] + "****" + value[-4:]


def build_runtime_cfg(db: Session, values: dict, secret_box: SecretBox) -> dict:
    """把主配置 + 名单/指令/验证码配置合成机器人 cfg 字典。"""
    captcha_setting = db.get(CaptchaAiSetting, SINGLETON_ID)
    providers = [
        {
            "name": r.name,
            "api_key": secret_box.decrypt(r.api_key_enc),
            "base_url": r.base_url,
            "model": r.model,
        }
        for r in db.scalars(select(CaptchaAiProvider)
                            .order_by(CaptchaAiProvider.sort_order))
        if r.enabled
    ]
    dual_partners = [
        (r.dao_id, r.count)
        for r in db.scalars(select(DualPartner)
                            .order_by(DualPartner.sort_order))
    ]
    gift_whitelist = [
        r.qq for r in db.scalars(select(GiftWhitelist)
                                 .order_by(GiftWhitelist.sort_order))
    ]
    custom_commands = [
        {"time": r.time, "command": r.command, "count": r.count,
         "interval": r.interval}
        for r in db.scalars(select(CustomCommand)
                            .order_by(CustomCommand.sort_order))
        if r.enabled
    ]
    cfg = dict(values)
    cfg["captcha_ai_providers"] = providers
    cfg["captcha_ai_timeout"] = float(captcha_setting.timeout)
    cfg["captcha_ai_confidence_threshold"] = float(
        captcha_setting.confidence_threshold)
    cfg["captcha_click_action"] = (
        captcha_setting.click_action or values.get("captcha_click_action"))
    cfg["_dual_partners"] = dual_partners
    cfg["_custom_commands"] = custom_commands
    cfg["auto_gift_whitelist"] = gift_whitelist
    return cfg
